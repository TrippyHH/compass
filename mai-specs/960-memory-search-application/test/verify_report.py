"""Verify the published pairing, scope isolation, costs, and offline reader."""

import json
import re
from pathlib import Path

from probe_metrics import replay_rank, summarize_probes
from statistics960 import summarize


def verify(directory: Path):
    data = json.loads((directory / "retail-960-paired.json").read_text())
    rows = data["rows"]
    assert data["model"] == "gpt-6.1-sol"
    assert len(data["cases"]) == 21 and len(data["controls"]) == 9
    assert len(rows) == len({v["ref"] for v in rows.values()}) == 186
    assert not data["audit"]["disabledReads"]
    tasks = data["cases"] | data["controls"]
    for key, row in rows.items():
        case = tasks[key[2:]]
        assert len(row["review"]) == 2
        assert row["review"][0] == row["review"][1] or row["reviewNotes"]
        if row["ok"]:
            assert row["answerOk"] and row["answer"] and row["status"] == "completed"
            assert not case["ledger"] or row["ledger_reads"]
            if case["trigger"] and not case["oracle"]:
                assert any(
                    call["tool"] == "memory_search"
                    and call["mode"] in ("hybrid", "lexical_fallback")
                    for call in row["recall"]
                )
        if key[1] == "A":
            assert not row["preload"] and not row["declared"]
        if key[1] in "ABD":
            assert not row["recall"] and not row["searchAvailable"]
            assert not set(row["declared"]).intersection({"memory_search", "memory_get"})
        if key[1] == "D" and row["work"]:
            assert sorted(row["preload"]) == sorted(case["oracle"])
        if key[:2] == "NC" and row["work"]:
            assert row["available"] and row["policy"] == 1
        assert not any(k in row for k in ("id", "session", "request_id", "run_id", "actor"))
    assert data["summary"] == summarize(data)
    assert data["panels"] == summarize_probes(data["probes"])
    assert data["rank"] == json.loads(json.dumps(replay_rank(data["probes"])))
    unique = set()
    for q in data["probes"]:
        key = (q["version"], q["size"], q["mode"], q["query"])
        assert key not in unique
        unique.add(key)
        assert q["batch"] != "lost" or q.get("error")
        assert [v["id"] for v in q["candidates"][:5]] == q["ranked"]
        assert not {"remote", "prev", "prev2", "foreign"} & {v["id"] for v in q["candidates"]}
    assert len(unique) == (12 + 5 + 17 * 2) * 3 * 2
    html = (directory / "EVAL_REPORT.html").read_text()
    assert not re.search(r"<script\s+src=", html)
    assert "/*REPORT_" not in html
    payload = html.split('<script id="dataset" type="application/json">')[1].split("</script>")[0]
    reader = json.loads(payload)
    assert reader["rows"] == rows and reader["summary"] == data["summary"]
    assert reader["conclusion"]["title"] in (directory / "EVAL_REPORT.md").read_text()
    print(f"Verified {len(rows)} sessions, {len(unique)} probe slots and both editions.")


if __name__ == "__main__":
    verify(Path(__file__).resolve().parent)
