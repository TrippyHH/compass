# 990 实施记录

> 日期：2026-12-02｜Profile：standard｜状态：功能、契约、自动检查与本地 Docker Langfuse 实测完成；浏览器视觉、BFF 管理入口、队列/关闭压测未执行
> [BRIEF](BRIEF.md) · [PRD](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_14_model_governance/learning-materials/lesson-14-learning-materials/PRD.md) · [技术方案](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_14_model_governance/learning-materials/lesson-14-learning-materials/TECH_DESIGN.md)

## 交付范围

| 区域         | 内容                                                                                                                                                                                             |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 观测配置     | `observability/config.py`：启用/采样/环境/正文开关/实例 ID；地址只允许 loopback 或 Compose 服务名 HTTP；非法采样率或显式启用时的非法固定地址阻止启动；缺 Key 时 NoOp + unconfigured              |
| 字段与正文   | `fields.py` 白名单（64 属性、256 字符、16 事件、0 links）；`content.py` 每侧 16 KiB、凭据过滤、续接 token 与私有思考排除                                                                         |
| 传播         | `propagation.py`：合法 W3C traceparent/tracestate 提取，非法/全零新建本地根；显式注入工具；不读写 baggage                                                                                        |
| 导出护栏     | `exporter.py`：scope/span 名/属性/事件复核，清除 tracestate，正文关闭时删除 input/output，批次失败计数与 last_export                                                                             |
| SDK 生命周期 | `runtime.py`：独立 TracerProvider、ParentBased 根采样、BSP 512/64/1000ms、OTLP HTTP 2s、本地 MeterProvider、33s 关闭上限                                                                         |
| 显式句柄     | `handles.py`：根 / Logical / Attempt / route / wait / backoff / finalize；首片段在 sink 前捕获；仅 Attempt 写 usage/cost；失败/取消状态映射                                                      |
| HTTP 关联    | Chat、Provider 测试、可靠性演示建立根；中间件输出 `X-Compass-Trace-Id` / `X-Compass-Trace-Sampled`；状态与对比接口仅平台 manage                                                                  |
| 执行链路     | ModelService 在 prepare 前建立 Logical Call、finish 后结束；Executor 记录每次取槽、退避与 Attempt；Runtime 在 publish 前回调首片段；LiteLLM 使用逐调用 async 回调与本地 completion_cost 兜底     |
| 路由         | 分类/主生成共享父期限；路由选中时写 route Span 与根 metadata；主推理首片段写根 first_visible                                                                                                     |
| 固定对比     | `observability/summary.py`：Langfuse `/api/public/v2/metrics`，每模型 7 个查询、共 14 个；4 并发、2s 单查询、8s 总预算、256 KiB/100 行上限；成功率为 null 而非 0                                 |
| 契约         | `ObservabilityStatus`、`ModelComparison(Row)` 由 `schemas.py` 生成 JSON Schema 与 OpenAPI；Web 运行时 Ajv 校验                                                                                   |
| Web BFF      | 平台状态（附加固定公开 Langfuse URL）、固定对比代理、Chat/测试/可靠性响应头透传；租户 403；浏览器 trace 头不读取                                                                                 |
| Web UI       | `features/models/observability-panel.tsx`：状态、刷新、导出降级提示、Langfuse 新标签页、固定对比表与未知/已知部分；Chat 与 Provider 测试展示调用编号/观测编号/采样说明与复制反馈；窄屏 id 可换行 |
| 部署         | `deploy/compose/observability.yaml` 6 服务、独立项目/卷、仅 8104 loopback；根 Compose 可选 env_file；`scripts/observability.mjs` 与 `pnpm observability`；`deploy/observability/README.md`       |
| 配置与文档   | `COMPASS_OBSERVABILITY_*`、`COMPASS_LANGFUSE_*`；Agent/部署/根规则与 `.env.example` 同步                                                                                                         |

### 关键行为

1. 根 Span 在服务身份与作用域校验之后建立；取消、断流与记录收尾失败都结束同一个根，不新建第二次尝试。
2. Logical Call 在 `ModelService._prepare` 的 `place_call` 之前建立，因此准备失败、零 Attempt 过载与超时都有明确终态；`_finish` 结束后才结束 Logical。
3. Attempt 在取槽成功且期限复查后建立；Runtime 返回/取消/清理结果确定后结束。`record_write_failed` 使 Logical 与根失败，但成功 Attempt 仍保持 completed。
4. 首片段只在 `CallSession.publish` 收到 text/tool delta 且转交 sink 前记录；Thinking 元信息不触发；非流式不写 `completion_start_time`。
5. 用量按字段聚合；父级记录已知部分之和并统计未知尝试数，任一经发送尝试缺字段时 `usage_complete=false`，不把缺失字段当零。只有用量完整、结果已知且 SDK 给出有限非负金额时才写 `complete_estimate` 与原生 cost_details；否则 `unknown`。
6. 正文关闭时 Attempt 不写 input/output，GuardedExporter 再次删除；开启时仅已采样 Attempt 写入，凭据正则替换、超长内容预览并追加截断标记。
7. 导出失败只更新本进程计数；没有同步 flush、没有遥测驱动的模型重试；关闭先沿原 root task 生命周期，再在 33 秒内关闭 SDK，允许丢弃。
8. 固定对比按 Provider UUID + 当前模型标识双条件筛选；状态查询失败整行 unavailable，未知用量/费用使行 partial；14 个查询在 4 并发下最多 8 秒，失败返回类型化 `observability_unavailable`。
9. BFF 只透传正则匹配的 32 位小写 hex 与 0/1；状态 DTO 的 Langfuse 入口来自服务端固定配置，空或非法时禁用打开。
10. 取消路径改为协作式 stop event 停轮询，避免 Starlette `is_disconnected` 的已取消 anyio scope 吞掉任务取消（本次实现发现并修复的既有隐患）。

## 与设计/基线的差异

1. **Langfuse 版本与 digest**：web/worker/postgres/clickhouse/redis 使用设计登记版本并从镜像仓库解析多架构 digest 固定；MinIO 使用设计指定的 Chainguard 发行，但上游只有滚动标签，因此以 `latest-dev@sha256:b9fcc8e7…` 固定（dev 变体保留 busybox 供健康检查使用），无法给出有日期的 tag。
2. **MinIO 桶初始化**：为保持“6 服务”不新增 `minio-init` 容器，MinIO 服务在启动命令中创建 `langfuse` / `langfuse-media` 目录桶；容器使用 Chainguard `latest-dev` 以提供 shell 与健康检查工具。
3. **BFF 对比参数**：Agent 保持设计规定的重复 `provider_ids`；Web BFF 使用 `provider_a` / `provider_b` / `window` 单值查询（现有 `queryValues` 拒绝重复键），由 BFF 映射为 Agent 的两个 `provider_ids`。
4. **Metrics v2 契约**：Langfuse 4.75 使用单个 `query` JSON，响应键为 `<aggregation>_<measure>`（`count_count`、`avg_latency`、`sum_totalCost`），latency 为毫秒；metadata 过滤使用 `column=metadata` + `key` + `type=stringObject`，environment 使用顶层列。已在本地 4.75 实测。
5. **单节点适配**：ClickHouse 显式 `CLICKHOUSE_CLUSTER_ENABLED=false`，否则迁移要求 Zookeeper；Redis 容器注入密码供 `redis-cli` 健康检查；MinIO 使用 Chainguard dev 变体并在启动命令创建目录桶。
6. **正文采集默认**：local 且开关留空时默认开启；其他环境默认关闭；课堂哨兵验收显式设置 `COMPASS_OBSERVABILITY_CAPTURE_CONTENT=false`。
7. **未新增迁移**：本期无业务库结构变化，故不生成 SQL 或迁移；Langfuse 原生迁移由镜像负责。
8. **可靠性演示**：根与每次演示调用复用同一观测运行时，标记 `environment=showcase` 与 `simulation=true`，不进入 local 模型对比。

## 已执行验证

| 检查                                                                                                                                                   | 结果                                                                                                                                                                                                                                                                                 |
| ------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `pnpm lint -F agent`                                                                                                                                   | Ruff 检查通过；73 个文件格式已符合                                                                                                                                                                                                                                                   |
| `pnpm typecheck -F agent`                                                                                                                              | Pyright 0 errors, 0 warnings                                                                                                                                                                                                                                                         |
| `pnpm test -F agent`                                                                                                                                   | 180 passed，1 skipped（PostgreSQL 集成未设置专用连接）；新增观测单元/接口/集成测试 30 项                                                                                                                                                                                             |
| `pnpm build -F agent`                                                                                                                                  | wheel 与 sdist 构建成功                                                                                                                                                                                                                                                              |
| `pnpm lint -F web`                                                                                                                                     | ESLint 0 warning                                                                                                                                                                                                                                                                     |
| `pnpm typecheck -F web`                                                                                                                                | `next typegen` + `tsc --noEmit` 通过                                                                                                                                                                                                                                                 |
| `pnpm test -F web`                                                                                                                                     | 14 个文件、62 项通过；新增观测契约/响应头/配置 6 项                                                                                                                                                                                                                                  |
| `pnpm build -F web`                                                                                                                                    | Next.js 16.4.1 生产构建通过                                                                                                                                                                                                                                                          |
| `pnpm contracts:check`                                                                                                                                 | 生成契约与 Python 源一致                                                                                                                                                                                                                                                             |
| `docker compose --project-name compass-observability --env-file <临时env> -f deploy/compose/observability.yaml --profile observability config --quiet` | Compose 语法与变量插值通过                                                                                                                                                                                                                                                           |
| `node scripts/observability.mjs --help` / `init` / `status`                                                                                            | 帮助、私有文件生成（stack/agent/web 三份 0600 文件）与状态查询可用；重复 init 以非零退出并拒绝覆盖                                                                                                                                                                                   |
| 镜像与栈健康                                                                                                                                           | 经 Docker Desktop 代理拉取 6 个固定 tag@digest 镜像；`pnpm observability up` 启动六服务，Web 与四类存储 healthy、Worker running；`/api/public/health` 返回 4.75.0                                                                                                                    |
| 登录、项目与 Key                                                                                                                                       | NextAuth 管理员登录成功；项目 `Compass Local` 与管理员存在；项目 Basic Key 调用 Metrics API 返回 200                                                                                                                                                                                 |
| 停止/重启/离线                                                                                                                                         | `down` 保留 5 个卷；再次 `up` 后 59 条历史 observation 可查；恢复 Docker 原代理设置并重启后，使用缓存镜像离线 `up` 成功                                                                                                                                                              |
| 真实 Trace                                                                                                                                             | 一轮 Chat 生成 10 个 Span：request、route、两个 logical、wait、attempt、finalize；分类/推理父子关系正确；Attempt 带 instance_id、usage、cost、TTFT                                                                                                                                   |
| 重试/失败/取消                                                                                                                                         | 429 后恢复为 1 Logical / 2 Attempt（第一 failed、第二 completed）；401 只 1 Attempt；客户端断流 attempt canceled；断流时记录写被取消会把 inference logical 标为 record_write_failed（见限制）                                                                                        |
| 真实固定对比                                                                                                                                           | 14 个查询返回 Flash/Pro/未知价格三行；成功/失败、耗时、已知/未知 Token 与费用正确；未知价格模型 `known_estimated_usd=null`                                                                                                                                                           |
| 导出降级与正文边界                                                                                                                                     | 栈停止时 Chat 仍 completed，状态 `export_errors=1/last_export=failure`，重启后恢复 success；正文关闭时哨兵在 observation 与 Agent 日志 0 命中，Attempt input/output 为空                                                                                                             |
| 传播与双实例                                                                                                                                           | 可信 traceparent 采样 1 继承；采样 0 不导出；非法头新建本地根；两个 Agent 实例 instance_id 独立且状态分别返回                                                                                                                                                                        |
| Provider / SystemOne 测试                                                                                                                              | LLM Provider 测试与 SystemOne 决策测试均 5 个 Span、stage=test、无分类阶段；决策 usage 为 8/2                                                                                                                                                                                        |
| 观测测试重点                                                                                                                                           | 父子与 trace 一致、重试 1 Logical/2 Attempt、取消保留编号、record_write_failed 提升根失败、TTFT 与 completion_start、未知用量/费用不写 0、正文哨兵与 16 KiB 截断、GuardedExporter 丢弃未登记属性/事件/tracestate、导出失败计数、ParentBased 继承、固定 14 查询与 partial/unavailable |
| `git diff --check`                                                                                                                                     | 通过，无空白错误                                                                                                                                                                                                                                                                     |
| 变更文件 Prettier / Ruff format 检查                                                                                                                   | 变更文件全部符合 Prettier；`.agents/rules/AGENTS.md` 与 mai-specs 以 `--ignore-path NUL` 检查通过；Agent Ruff 格式 73 文件通过                                                                                                                                                       |

## 未验证项与限制

1. **浏览器视觉与交互**：未在 Chromium 中截图核对调用信息、复制反馈、对比表、错误重试与 375px 换行；类型检查、生产构建与 BFF 单测通过不能替代视觉验收。
2. **Web BFF 管理入口端到端**：平台管理员登录 Web、打开“调用观测”并触发状态/对比请求未实际执行；已验证 Agent 直连状态/对比、BFF 单元测试与固定 URL 校验。
3. **队列满与关闭压测**：未做 512 队列压力、真实积压关闭或 33 秒边界计时；关闭路径由单元测试与实现常量约束。
4. **客户端断流的记录写边界**：真实断流会让 inference logical 以 `record_write_failed` 结束而根保持 canceled；服务层取消测试为 canceled。该差异来自断流取消同时中断了记录写任务，未进一步改变取消语义。
5. **真实供应商估价与缓存细类**：模型调用使用本地兼容服务，未知价格模型验证为 unknown；未验证真实供应商缓存命中、流式回调晚到与价格目录变化。
6. **Langfuse v4 events_only 限制**：`GET /api/public/traces` 在 v4 events_only 返回 404；Trace 树通过 v2 Observations API 核对，未在 UI 中人工查看趋势图与 Trace 页面。
7. **SystemOne 真实服务**：决策测试使用本地 `/systemone` 兼容响应，未连接 TypeSafe/阿里云真实决策服务。
8. **全仓 `pnpm check` / `pnpm format:check` / `pnpm test:tooling`**：`format:check` 仍被既有 `.claude/settings.json`（非 JSON 的软链接内容）阻断；`test:tooling` 在本次 Windows 环境出现格式化 Hook、smoke 与 workspace 发现失败，未定位到本次改动引入的新失败。本次按改动范围执行应用级 lint / typecheck / test / build、契约检查与变更文件格式检查。
