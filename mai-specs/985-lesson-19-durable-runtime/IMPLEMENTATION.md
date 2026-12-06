# 985 实施记录

> 依据：[PRD](../spec/PRD.md)、[TECH_DESIGN](../design/TECH_DESIGN.md)｜日期：2026-12-06

## 交付

| 模块 | 文件 |
| --- | --- |
| 表/迁移 | `models/entities.py`、`migrations/versions/0005_durable_runtime.py`、`db/main/sql/*` |
| 存储 | `runtime/store.py`、`main.py` 装配 |
| Run 写入 | `run_api.py` 启动/终态/等待钩子 |
| API | `GET /v1/analysis/sessions`、`GET /sessions/{id}`、`POST /runs/{id}/decision` |
| Web | BFF 会话/决定路由、历史列表与事件回放、`RunSessionDetail` 类型 |
| 测试 | `test_durable_runtime.py`、Web `analysis-run.test.ts` |

## 设计偏差

1. 无 Redis Streams/Outbox；终态批量写 SQL。
2. 无 Checkpoint/Resume/Retry/Attempt 全量。
3. 决定只记录批准/拒绝，不接续原 Run，不执行动作。
4. 同一 requestId 返回冲突，不重放；同 Session 追问复用 session_id 和服务端历史。
5. 历史列表最近 50 个，无稳定 URL/分页。
6. Web 历史列表、审批按钮和回放未做浏览器验收。

## 验证

| 检查 | 结果 |
| --- | --- |
| Agent pytest | 274 passed / 2 skipped |
| Web vitest | 89 passed（16 文件） |
| Agent/Web lint/typecheck | 通过 |
| Web build | 通过 |
| SQL/契约/工作区 | 通过 |
| 真 PostgreSQL 动态 Run | completed，Session 可读 |
| 真 PostgreSQL 预算等待 | waiting → approved → completed（不执行实际副作用） |

## 未完成

Redis Streams、Outbox、Checkpoint/Resume、Attempt 表、权威服务端历史、审批执行/效果幂等、浏览器验收。不得以本切片宣称第 19 课完整通过。