# 需求路线图

## 规划中

| 需求 | 标题                                                                                          | 规格     | 优先级 | 说明                                                                                                                   |
| ---- | --------------------------------------------------------------------------------------------- | -------- | ------ | ---------------------------------------------------------------------------------------------------------------------- |
| 999  | [Compass 产品立项与课程 Landing Page App](999-compass-product-course-landing-app/BRIEF.md)    | standard | P1     | 完成 Compass 电商 DataAgent 的产品需求定义与交互原型开发，并开发面向《企业级Agent工程架构实战营》的多个 Landing Page。 |
| 997  | [Home 优化与课程内容完善](997-home-course-content-improvement/BRIEF.md)                       | standard | P1     | 优化 Compass Home 的课程展示与学习指南，完善课程全貌、学习路径、实战任务及交付说明，提升整套课程内容的完整性与一致性。 |
| 993  | [第 11 课：企业级 LLM Runtime 架构选型、多模型接入与管理](993-lesson-11-llm-runtime/BRIEF.md) | standard | P1     | 为 Compass 完成 LLM Runtime 技术架构选型、多模型统一接入与真实调用调通，并提供相应的模型配置、连接测试与基础管理能力。 |
| 984 | [第 20 课：异步 Runtime 与故障恢复](984-lesson-20-fault-recovery/BRIEF.md) | standard | P1 | 实现异步任务接收、Worker 执行、租约接管、租户资源治理和运行事件恢复。 |

## 进行中

| 需求 | 标题                                                                           | 规格     | 优先级 | 说明                                                                                                                                                                                         |
| ---- | ------------------------------------------------------------------------------ | -------- | ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 990  | [第 14 课：模型调用可观测与运营治理](990-lesson-14-model-governance/BRIEF.md)  | standard | P1     | Agent 观测句柄、响应头、固定对比、Web 观测小节与独立 Langfuse Compose/脚本已交付；本地栈、真实 Trace/重试/导出降级/双实例与固定对比已实测，浏览器视觉、BFF 管理入口与压测未执行。            |
| 996  | [RAG 业务知识文档数据生产](996-rag-knowledge-document-seeding/BRIEF.md)        | standard | P1     | 23 篇文档已生成，附 206 条原句引用、101 个章节片段与 14 个演示案例；离线检查通过，待业务审阅，向量接入未执行。                                                                               |
| 994  | [本机 Docker 确定性部署入口](994-local-docker-deploy/BRIEF.md)                 | simple   | P1     | 命令、隔离测试与构建已交付；本机 Docker I/O 异常，真实容器验收待完成。                                                                                                                       |
| 992  | [第 12 课：两级意图分流与模型路由](992-lesson-12-multi-model-routing/BRIEF.md) | standard | P1     | 分类、字典特征、fixed/auto/SC-39 选模与统一响应已实现，Agent/Web 检查与构建通过；真实 JEV/Flash/Pro 联调、专用 PostgreSQL 集成测试与 1440/375px 浏览器验收通过，768px 与键盘逐项验收待补充。 |
| 985 | [第 19 课：完整运行持久化与 Human in the Loop](985-lesson-19-durable-runtime/BRIEF.md) | standard | P1 | PostgreSQL 持久 Session/Message/Run/Wait、会话列表/详情、同 Session 追问、HITL 批准/拒绝收口与 Web 历史回放切片已交付；Redis Streams、Checkpoint/Resume、Attempt 全量、动作执行与浏览器验收未完成。 |
| 986 | [第 18 课：统一工具执行、MCP 与 Sandbox](986-lesson-18-tool-runtime/BRIEF.md) | standard | P1 | M4 垂直切片：工具注册/策略/派发、OpenSandbox Docker、Artifact、审批等待、分析过程与运行策略治理页已交付；NFS、MCP、审批恢复与真实环境验收未完成。 |
| 987 | [第 17 课：从自主循环到混合编排](987-lesson-17-hybrid-workflow/BRIEF.md) | standard | P1 | 三场景垂直切片、工作流资产/保存邀请/管理页、固定提案等待与基础执行树已交付；Node vm/确定性 SubAgent 替代课程 QuickJS/模型子任务，真实环境与完整 AC-07/11/15 待验。 |
| 988 | [第 16 课：从 ReAct 到 Plan-and-Execute 建立受控自主执行](988-lesson-16-autonomous-harness/BRIEF.md) | standard | P1 | Todo 规划、三层验证、四维预算、停止与人工移交、受控临时查数及 Chat 计划浮条已交付；Agent 245 项、Web 79 项测试与构建/契约通过，真实模型、发布库与浏览器验收待环境。 |
| 989 | [第 15 课：从 LLM Runtime 到 Agent Runtime 搭建执行内核](989-lesson-15-agent-runtime/BRIEF.md) | standard | P1 | Run/BFF/Chat/契约/文档已交付；Agent 198 项、Web 71 项测试与受控上游/独立 Retail 库/浏览器联调通过，真实发布库 a_east 与真实模型工具调用待环境。 |

## 已完成

| 需求 | 标题                                                                                  | 规格     | 优先级 | 说明                                                                                      |
| ---- | ------------------------------------------------------------------------------------- | -------- | ------ | ----------------------------------------------------------------------------------------- |
| 991  | [第 13 课：可靠模型执行与可靠性模拟](991-lesson-13-reliable-model-execution/BRIEF.md) | standard | P1     | 两次同快照尝试、共享 Gate、执行摘要与 11 场景模拟已交付；浏览器视觉与负载验收未执行。     |
| 995  | [Web 工程基座与完整界面框架](995-web-management-foundation/BRIEF.md)                  | standard | P1     | 8 表基座与原型完整框架已交付；21 项 AC 验收、代码复评通过，Agent/Memory 业务保留空页。    |
| 998  | [初始化业务数据生成与数据库导入工具](998-business-data-seeding-tool/BRIEF.md)         | standard | P1     | 诊断增量与学员单 SQL 完成；retail_v3 已发布，普通角色空库实导及三种子验收通过，旧版保留。 |