# 990 第 14 课 模型调用可观测与运营治理

> Feature 990｜Profile standard｜状态：Agent 观测运行时、响应头关联、平台自诊断、固定只读模型对比、Web 调用信息与观测小节、独立 Langfuse Compose 与运维脚本已完成；自动检查与本地 Docker Langfuse 实测通过。浏览器视觉、BFF 管理入口、队列/关闭压测未执行。
> [PRD](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_14_model_governance/learning-materials/lesson-14-learning-materials/PRD.md) · [技术方案](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_14_model_governance/learning-materials/lesson-14-learning-materials/TECH_DESIGN.md) · [实施记录](IMPLEMENTATION.md)

## 目标

在既有路由、ModelService、ReliableExecutor、Runtime 与 Adapter 链路内接入显式 OTel 观测，不重写执行参数。每轮请求创建一个根 Span，分类/主模型各一个 Logical Call，每次真实 Runtime 尝试一个 Attempt；安全元信息经有界后台队列导出到独立 Langfuse 栈。Compass 增加响应头关联、平台自诊断与固定只读双模型对比；Trace 树与趋势图复用 Langfuse。不新增统计库、通用控制面、Collector/Kafka、Prompt 管理或强审计账本。

## 范围

- 新增 `apps/agent/src/compass_agent/observability/`：配置校验、字段白名单、受限正文采集、W3C 传播、GuardedExporter、显式请求/逻辑/尝试句柄、SDK 生命周期与固定 Metrics 查询。
- 独立 TracerProvider + ParentBased 根采样；BSP 512 / 64 / 1 秒，OTLP HTTP 2 秒；关闭先在原根任务生命周期后执行，上限 33 秒。
- Chat / Provider 测试 / 可靠性演示建立根 Span；分类、路由、主模型、排队、退避、尝试、首片段与元记录收尾均有固定名称与安全字段。仅 Attempt 写原生 usage/cost。
- 响应头 `X-Compass-Trace-Id` / `X-Compass-Trace-Sampled`；BFF 只透传正则匹配值，浏览器输入 trace 头被丢弃。
- `GET /v1/models/observability` 与 `GET /v1/models/observability/summary`；后者只接受两个不同 Provider UUID 与 1h/24h/7d，服务端固定 14 个 Langfuse Metrics 查询。
- Web BFF 增加平台状态/对比代理、Langfuse 固定公开入口、Chat 与 Provider 测试的编号展示与复制；平台管理页新增“调用观测”小节。
- 新增独立 `deploy/compose/observability.yaml`、`scripts/observability.mjs`、`pnpm observability <init|up|status|logs|down>` 与运维 README；根 Compose 的 Agent/Web 可选读取私有 `work/observability/*.env`。
- 无业务库结构变更；不新增迁移、表或字段。

## 验收

| 范围                | 判定方式                                                                       | 状态                            |
| ------------------- | ------------------------------------------------------------------------------ | ------------------------------- |
| 关联与父子关系      | 一轮调用 1 根、分类/推理 Logical、每次尝试 Attempt；trace_id 相同、parent 正确 | 自动测试通过                    |
| 状态与收尾          | 重试、取消、过载、记录写失败区分 Attempt 成功与逻辑/根失败                     | 自动测试通过                    |
| 首片段与耗时        | 流式 Attempt 写 first_visible_ms/completion_start_time；非流式不写             | 自动测试通过                    |
| 用量与估价          | 仅 Attempt 写 usage/cost；未知不写 0；父级只写已知/未知计数                    | 自动测试通过                    |
| 正文边界            | 关闭采集时导入/导出均无哨兵；开启时过滤凭据、每侧 16 KiB 截断                  | 自动测试通过                    |
| 传播与采样          | 合法 traceparent 继承；非法/全零不接入；ParentBased 继承远程采样               | 自动测试通过                    |
| 导出降级            | 后端异常只更新本进程计数与 last_export，模型结果不变                           | 自动测试通过                    |
| 平台权限            | 状态/对比仅平台管理员；租户直接请求 403；响应 no-store                         | 自动测试通过                    |
| 固定对比            | 两模型、三窗口、14 个查询；未知/部分/不可用不伪造零                            | 自动测试通过                    |
| Docker 首次启动     | 6 服务启动、8104 登录、项目 Key、重启保留卷                                    | 通过（本地实测）                |
| 真实 Trace 与双实例 | Langfuse 检索分类/Attempt、instance_id、跨实例聚合；导出降级                   | 通过（v2 Observations/Metrics） |
| 真实对比与正文边界  | Flash/Pro/未知价格对比；关闭采集哨兵在观测与日志 0 命中；栈停机模型仍完成      | 通过（本地实测）                |
| 浏览器视觉          | 编号复制、窄屏换行、对比表与错误重试                                           | 未执行                          |

## 数据库变更登记

本期无 Agent/main 或 Web/main 结构变更，不新增迁移、SQL、表、字段或索引。Langfuse 的 PostgreSQL/ClickHouse schema 与迁移由固定镜像自行管理，Compass 不直连其表。

## 兼容与回退

- 旧 Web + 新 Agent：忽略新响应头，协议不变。
- 新 Web + 旧 Agent：无观测头/管理端点时显示未启用或不可用。
- 禁用或删除 `work/observability/*.env` 后重建 Agent/Web 回到原行为；回退不删除 Langfuse 卷。
