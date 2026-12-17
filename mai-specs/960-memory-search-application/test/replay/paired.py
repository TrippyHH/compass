"""Offline evaluation helpers. Import only from an isolated test process."""

import json
import os
from pathlib import Path
from random import Random
from time import monotonic
from uuid import UUID, uuid5

GROUPS = tuple(v + arm for v in "ON" for arm in "ABCD")
MODES = ("lexical", "cached", "online")


def _write_new(path: Path, data: dict):
    # Keep the claim even if a worker dies before the Web receipt arrives.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())


class Batch:
    """One immutable plan per independent batch, shared by every worker."""

    def __init__(
        self, directory: Path, batch_id: UUID, bank: dict, *, provider_id: str, scope: dict
    ):
        batch_id = UUID(str(batch_id))
        if not provider_id or not scope.get("tenantId") or not scope.get("workspaceId"):
            raise ValueError("An explicit provider and workspace are required")
        # Keep only the frozen problem definitions, never prior answers.
        bank = json.loads(
            json.dumps({k: bank.get(k, {}) for k in ("cases", "controls", "seeds", "probes")})
        )
        self.root = directory / str(batch_id)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.id = batch_id
        self.scope = {name: scope[name] for name in ("tenantId", "workspaceId")}
        self.provider_id = provider_id
        self.probes = {
            p["query"]: (tuple(p["required"]), bool(p.get("heldout"))) for p in bank["probes"]
        }
        self.excluded = {k for k, item in bank["seeds"].items() if item.get("control_scope")}
        self.cases = bank["cases"]
        self.controls = bank.get("controls", {})
        if self.controls.keys() & self.cases.keys():
            raise ValueError("Controls and primary tasks must have different identifiers")
        manifest = {
            "model": "gpt-6.1-sol",
            "provider": provider_id,
            "scope": self.scope,
            "cases": self.cases,
            "controls": self.controls,
            "seeds": bank["seeds"],
            "probes": bank["probes"],
        }
        path = self.root / "plan.json"
        try:
            _write_new(path, manifest)
        except FileExistsError:
            if json.loads(path.read_text(encoding="utf-8")) != manifest:
                raise ValueError("Input changed within a frozen batch") from None

    def tasks(self, group):
        if group not in GROUPS:
            raise ValueError("Unknown experimental group")
        return self.cases | self.controls if group.endswith("D") else self.cases

    def order(self, arms="ABCD", seed=960):
        """Shuffle once per question, interleave versions, keep variants in D only."""
        rng = Random(seed)
        groups = [group for group in GROUPS if group[-1] in arms]
        keys = sorted(self.cases | self.controls)
        rng.shuffle(keys)
        for key in keys:
            rng.shuffle(groups)
            for group in groups:
                if key in self.tasks(group):
                    yield group, key

    def request_id(self, group, key):
        return uuid5(self.id, f"chat/{group}/{key}")

    def submit(self, web, group: str, key: str) -> dict:
        """The authenticated Web client must already route to this group's isolated Agent."""
        task = self.tasks(group)[key]
        rid = str(self.request_id(group, key))
        _write_new(self.root / f"{rid}.submitted", {"group": group, "key": key, "requestId": rid})
        response = web.post(
            "/api/web/v1/analysis/sessions/submit",
            json=self.scope
            | {
                "question": task["question"],
                "requestId": rid,
                "sessionId": None,
                "selection": {"mode": "fixed", "provider_id": self.provider_id},
            },
        )
        if response.status_code != 202:
            raise RuntimeError(f"Unexpected Web status {response.status_code}")
        data = response.json()
        receipt = {name: data[name] for name in ("runId", "sessionId")} | {"requestId": rid}
        _write_new(self.root / f"{rid}.accepted", receipt)
        return receipt

    async def probe(
        self, client, *, version, size, probe, mode, visible, vector=None, batch="main"
    ):
        """Use a version-local MemoryServiceClient and the frozen visible ID-to-key map."""
        if version not in ("O", "N") or mode not in MODES or len(visible) != size:
            raise ValueError("Check version, retrieval mode and authorized corpus size")
        identity = (tuple(probe["required"]), bool(probe.get("heldout")))
        if self.probes.get(probe["query"]) != identity:
            raise ValueError("Probe differs from the frozen gold")
        if self.excluded.intersection(visible.values()):
            raise ValueError("Foreign records in the evaluation allowlist")
        if not probe["required"] or not set(probe["required"]) <= set(visible.values()):
            raise ValueError("Positive probes must target authorized current records")
        if (mode == "cached") != (vector is not None):
            raise ValueError("Only the precomputed arm receives a vector")
        if mode == "online" and client.search_timeout_seconds != {"O": 0.25, "N": 1.5}[version]:
            raise ValueError("Incorrect vector budget for this version")
        key = uuid5(self.id, f"probe/{version}/{size}/{mode}/{probe['query']}")
        row = {k: probe[k] for k in ("query", "required", "heldout") if k in probe}
        row.update(version=version, mode=mode, size=size, batch=batch)
        _write_new(self.root / f"{key}.submitted", row)
        args = dict(query=probe["query"], memory_types=[], limit=5, as_of=None)
        started = monotonic()
        try:
            if mode == "online":
                from compass_agent.memory.client import timed_hybrid_search

                if version == "N":
                    from compass_agent.memory.client import SearchDiagnostics

                    args["diagnostics"] = SearchDiagnostics()
                result, em, sm, _ = await timed_hybrid_search(
                    client, **args, budget=client.search_timeout_seconds
                )
                row.update(embedding_ms=em, search_ms=sm)
                if "diagnostics" in args:
                    row.update(args["diagnostics"].model_dump(mode="json"))
            else:
                result = await client.hybrid_search(**args, embedding=vector)
            trace = result["trace"]
            if not isinstance(trace["vector_used"], bool):
                raise ValueError("Missing vector participation")
            if mode != "online" and trace["vector_used"] != (mode == "cached"):
                raise ValueError("Vector usage does not match the requested control")
            ranked = [visible[str(item["id"])] for item in result["items"]]
            candidates = [
                {
                    "id": visible[str(item["id"])],
                    "score": item["final_score"],
                    "channels": item["channels"],
                }
                for item in trace["candidates"]
            ]
            if ranked != [item["id"] for item in candidates[:5]]:
                raise ValueError("Candidate order differs from visible results")
            row.update(
                ranked=ranked,
                candidates=candidates,
                used=trace["vector_used"],
                ms=round((monotonic() - started) * 1000, 2),
            )
        except Exception as error:
            # Record the error class only. Keep the original group and denominator.
            row.update(error=type(error).__name__, ranked=[], candidates=[], used=None, ms=None)
        _write_new(self.root / f"{key}.result", row)
        return row
