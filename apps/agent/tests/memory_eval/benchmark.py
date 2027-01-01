"""python -m tests.memory_eval.benchmark，读取本地实算向量并单独计量 HTTP。"""

import asyncio
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from compass_agent.memory.client import MemoryClientScope

from .fixtures import CASES, client_for, seeded
from .vectors import QUERIES


async def run():
    folder = Path(os.environ["MEMORY_EVAL_DIR"])
    vectors = json.loads((folder / "vectors.json").read_text(encoding="utf8"))
    scope = MemoryClientScope(*(str(uuid4()) for _ in range(3)))

    async def embed(text):
        return vectors["queries"][text]

    client = client_for(scope, embed)
    with seeded(scope, vectors["docs"]) as ids:
        keys = {v: k for k, v in ids.items()}
        q = QUERIES["C03"]
        start = perf_counter()
        lexical = await client.search(q, mode="hybrid")
        cold = (perf_counter() - start) * 1000
        assert ids["M07"] not in str(lexical)
        times = []
        samples = {}
        for case, question in CASES["questions"].items():
            query = QUERIES.get(case, question)
            result = await client.retrieve(
                case, query=query, as_of="2025-09-15" if case == "C05b" else None
            )
            assert "rrf_score" not in result["xml"] and "final_score" not in result["xml"]
            trace = client.history[case]
            assert all(ids[k] not in str(trace) for k in ("M12", "M13"))
            samples[case] = [keys[k] for k in trace["selected"]]
            if case != "C05b":
                assert "M11" not in samples[case]
        assert "M07" in samples["C03"] and "M11" in samples["C05b"]
        ranks = next(
            x["ranks"] for x in client.history["C03"]["candidates"] if x["id"] == ids["M07"]
        )
        assert list(ranks) == ["vector"]
        # 12 个固定查询各测 10 次，按每次请求至解析完成的耗时计算最近秩。
        for n in range(10):
            for case, question in CASES["questions"].items():
                await client.retrieve(str(n) + case, query=QUERIES.get(case, question))
                times.append(client.history[str(n) + case]["http_ms"])

        async def timeout(_):
            await asyncio.sleep(1)
            return []

        fault = client_for(scope, timeout)
        item = await fault.retrieve("test", query=QUERIES["C10"])
        assert ids["M10-v2"] in item["xml"]
        prior = await fault.retrieve("detail", memory_id=ids["M10-v2"])
        assert ids["M10-v1"] in prior["xml"]
        event = fault.history["test"]
        assert event["degraded_reason"] == "embedding_timeout"
        summary = {
            "cold_lexical_ms": cold,
            "n": len(times),
            "p95": sorted(times)[113],
            "samples": samples,
            "vector_only": ranks,
            "fault": {
                k: event[k] for k in ("http_ms", "tool_ms", "embedding_ms", "degraded_reason")
            },
        }
        print(summary)
        (folder / "bench.json").write_text(
            json.dumps({**summary, "http_ms": times}, indent=2), encoding="utf8"
        )
        assert summary["p95"] <= 300


if __name__ == "__main__":
    asyncio.run(run())
