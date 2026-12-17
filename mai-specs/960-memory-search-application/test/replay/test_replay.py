"""No environment loading, service calls, API credentials or model invocations."""

import asyncio
import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

paired = run_path(str(Path(__file__).with_name("paired.py")))
isolation = run_path(str(Path(__file__).with_name("isolation.py")))
Batch = paired["Batch"]
isolated = isolation["isolated"]
PROBE = {"query": "库存约定", "required": ["a"]}


class ReplayTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bank = {
            "cases": {"k": {"question": "原题", "oracle": ["a"], "expected": "保密"}},
            "controls": {"v": {"question": "变体", "oracle": ["b", "a"]}},
            "probes": [PROBE],
            "seeds": {"a": {}, "b": {}},
        }
        self.params = dict(
            directory=Path(folder.name),
            batch_id=uuid4(),
            bank=self.bank,
            scope={"tenantId": "t", "workspaceId": "w", "private": "never sent"},
            provider_id="p",
        )
        self.plan = Batch(**self.params)
        self.web = Mock()
        self.web.post.return_value = Obj(
            status_code=202, json=lambda: {"runId": "run", "sessionId": "new"}
        )

    def test_frozen_groups_and_request_ids(self):
        order = list(self.plan.order())
        self.assertEqual(len(order), 10)
        self.assertEqual({a for a, k in order if k == "v"}, {"OD", "ND"})
        self.assertEqual(len({self.plan.request_id(*p) for p in order}), 10)
        self.assertEqual(order, list(Batch(**self.params).order()))
        self.bank["cases"]["k"]["question"] = "changed"
        with self.assertRaises(ValueError):
            Batch(**self.params)
        with self.assertRaises(KeyError):
            self.plan.submit(self.web, "OC", "v")
        other = Batch(**(self.params | {"batch_id": uuid4()}))
        self.assertNotEqual(other.request_id("NC", "k"), self.plan.request_id("NC", "k"))
        self.plan.submit(self.web, "NC", "k")
        payload = self.web.post.call_args.kwargs["json"]
        self.assertIsNone(payload["sessionId"])
        self.assertEqual(payload["selection"], {"mode": "fixed", "provider_id": "p"})
        self.assertEqual(payload["question"], "原题")
        self.assertTrue({"oracle", "expected", "private", "group"}.isdisjoint(payload))

    def test_exclusive_claim_across_workers(self):
        def worker(_):
            try:
                return Batch(**self.params).submit(self.web, "OB", "k")
            except FileExistsError:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(map(bool, pool.map(worker, range(8)))), 1)
        self.web.post.assert_called_once()

    def test_unknown_result_does_not_resubmit(self):
        self.web.post.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.plan.submit(self.web, "OA", "k")
        with self.assertRaises(FileExistsError):
            Batch(**self.params).submit(self.web, "OA", "k")
        self.web.post.assert_called_once()

    def test_scoped_d_injection_and_budget(self):
        fixtures = {"a": {"id": "1"}, "b": {"id": "2"}}
        trusted = Obj(actor_user_id="me", scope=Obj(tenant_id="t", workspace_id="w"))
        render = Mock()
        section = {"ids": ["2", "1"]}
        render.return_value = Obj(trace={"sections": {"active_business_context": section}})
        resolver = Mock(return_value=self.plan.request_id("ND", "v"))
        load = isolation["curated_loader"](self.plan, "ND", fixtures, "me", resolver, render)
        asyncio.run(load(None, trusted, "run", None))
        render.assert_called_once_with(
            {"active_business_context": [fixtures["b"], fixtures["a"]]}, [], None
        )
        section["ids"] = ["2"]
        with self.assertRaises(ValueError):
            asyncio.run(load(None, trusted, "run", None))
        resolver.return_value = self.plan.request_id("OD", "v")
        with self.assertRaises(KeyError):
            asyncio.run(load(None, trusted, "run", None))
        trusted.scope.tenant_id = "other"
        with self.assertRaises(PermissionError):
            asyncio.run(load(None, trusted, "run", None))

    def test_isolated_host_blocks_writes_and_restores_state(self):
        settings = Obj(
            database_url="postgresql:///compass_agent_test_local",
            compass_routing_flash_provider_id="p",
            compass_routing_pro_provider_id="p",
            compass_routing_jev_provider_id=None,
            compass_memory_enabled=True,
            compass_memory_async_extract_enabled=False,
            compass_memory_embed_search_timeout_ms=250,
        )
        catalog = Obj(
            selected=lambda _: [
                Obj(name=k) for k in ["memory_search", "memory_get", "query_metric"]
            ]
        )
        template = Obj(render=lambda p, body, v: body)
        recent = Obj(read=lambda: ["history"])
        client = Obj(save=None, forget=None, write_candidate=None, _request=None)
        sources = {
            "compass_agent.context_runtime": Obj(memory_provider=Obj()),
            "compass_agent.memory.client": Obj(MemoryServiceClient=client),
            "compass_agent.memory.recent_prompts": Obj(RecentPrompts=recent),
            "compass_agent.promptops": Obj(template=template),
            "compass_agent.settings": Obj(get_settings=lambda: settings),
            "compass_agent.tools": Obj(catalog=catalog),
        }
        with patch.dict(sys.modules, sources):
            with isolated(self.plan, "OB"):
                self.assertEqual([t.name for t in catalog.selected(None)], ["query_metric"])
                body = template.render(
                    "shared/fragments/memory-policy.md", "保留\n\nmemory_get", {}
                )
                self.assertEqual(body, "保留")
                self.assertEqual(recent.read(), [])
                with self.assertRaises(PermissionError):
                    asyncio.run(client.save())
            self.assertEqual(len(catalog.selected(None)), 3)
            self.assertEqual(recent.read(), ["history"])
            with self.assertRaises(RuntimeError), isolated(self.plan, "OA"):
                self.fail("Enabled memory in A")
            settings.compass_memory_enabled = False
            with isolated(self.plan, "OA"), self.assertRaises(PermissionError):
                asyncio.run(client._request())
            settings.database_url = "postgresql:///ordinary"
            with self.assertRaises(RuntimeError), isolated(self.plan, "OA"):
                self.fail("Non-test database")

    def test_probe_dict_shape_and_unknown_candidates(self):
        trace = {"id": "1", "final_score": 0.2, "channels": {"tag": 1}}
        response = {"items": [{"id": "1"}], "trace": {"candidates": [trace], "vector_used": False}}
        client = Obj(hybrid_search=AsyncMock(return_value=response), search_timeout_seconds=0.25)
        params = dict(version="O", size=1, probe=PROBE, visible={"1": "a"})
        row = asyncio.run(self.plan.probe(client, mode="lexical", **params))
        self.assertEqual(row["ranked"], ["a"])
        self.assertFalse(row["used"])
        with self.assertRaises(FileExistsError):
            asyncio.run(self.plan.probe(client, mode="lexical", **params))
        timed = AsyncMock(return_value=(response, 22, 3, 25))
        with patch.dict(
            sys.modules, {"compass_agent.memory.client": Obj(timed_hybrid_search=timed)}
        ):
            row = asyncio.run(self.plan.probe(client, mode="online", **params))
        self.assertEqual(row["embedding_ms"], 22)
        self.assertFalse(row["used"])
        trace["id"] = "unexpected"
        response["trace"]["vector_used"] = True
        row = asyncio.run(self.plan.probe(client, mode="cached", vector=[1], **params))
        self.assertEqual(row["error"], "KeyError")
        self.assertIsNone(row["used"])
        self.assertNotIn("unexpected", json.dumps(row))


if __name__ == "__main__":
    unittest.main()
