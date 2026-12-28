# 第 28 课实施记录

[简报](BRIEF.md) · [设计评审](review/design_review.md) · [验收报告](test/ACCEPTANCE_REPORT.md)

## 实施范围

个人基线为 `practice/L27@7706ed1`。本课保留已有模型协议、授权会话、消息私有存储与工具回执恢复逻辑。L28 课程输入固定在 `5d3d557eb8d9` 的需求与设计目录。管理面在 Web 中走既有同源代理，运行面由 Agent 为每次分析独立建立会话。

| 任务           | 实现和关键边界                                                                                                                                                                                                                                                                                                                | 验证          |
| -------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------- |
| 个人连接与市场 | [管理接口](../../apps/agent/src/compass_agent/api/plugins.py)与[目录服务](../../apps/agent/src/compass_agent/plugins/catalog_service.py)共享[准入检查](../../apps/agent/src/compass_agent/plugins/admission.py)。探测在事务外完成，保存时复核属主、版本和目录状态。目录仅保存脱敏检查报告，密文绑定用户、工作区、租户及连接。 | TC-04、05     |
| MCP 出站       | [客户端](../../apps/agent/src/compass_agent/tools/mcp/client.py)在解析后检查全部地址并固定拨号。握手兼容三种协议版本。[运行会话](../../apps/agent/src/compass_agent/tools/mcp/service.py)跳过可选故障端点，在调用前、中、后重新确认可用性。                                                                                   | TC-01、06     |
| 分层装配       | [运行入口](../../apps/agent/src/compass_agent/runtime/service.py)分开保存默认与手选集合。按需池存在时才注册运行级元工具。[检索索引](../../apps/agent/src/compass_agent/tools/tool_search_engine.py)只读取当前运行的远端工具。对短名、规范名和服务名做精确检索，关键词使用加权 BM25。                                          | TC-01～03     |
| 恢复和预算     | 每步将已激活工具按首次发现顺序追加到[原装配结果](../../apps/agent/src/compass_agent/tools/assembler.py)尾部。以模型实际接收的工具列表计算 32 项和 65,536 字节余量。检索回执受[执行日志](../../apps/agent/src/compass_agent/runtime/journal.py)保护，已提交调用按顺序重放，避免重复扣减和提前显示后续工具。                    | TC-03         |
| 观测           | [ContextOps](../../apps/agent/src/compass_agent/context_ops/queries.py)分开计算窗口命中率与单步声明节省比例。公开流只记录进度，授权视图显示服务与工具短名。OTel 只导出枚举和数量，查询词与连接地址不导出。                                                                                                                    | TC-07         |
| 页面与接口     | [BFF](../../apps/web/src/server/http/plugins-handler.ts)校验请求方法、路径、会话、CSRF 和生成的契约。插件页提供市场、我的插件、上架审核和模态抽屉。审核按租户及平台权限分开。                                                                                                                                                 | TC-04、05、08 |

## 运行和升级

1. 先备份个人 Agent 数据库，保留原加密密钥。个人 L27 停在 `0020`，本课以无 DDL 的 `0021` 连接到 `0022`。外部同号版本不代表相同历史，迁移前核对本仓库清单。参阅 [Agent 数据库说明](../../apps/agent/db/main/README.md)。
2. 执行 `pnpm db:migrate -F agent` 后启动新版 Agent 和 Web。既有连接保留密文、版本和已选工具，回填自定义来源、自动加载及已通过状态。新连接默认按需加载。Web 无新增表。恢复使用旧库备份与对应版本应用。
3. 按[演练指南](../../examples/showcases/lesson-28-mcp-plugins/README.md)显式登记预置。连接上限为每人每工作区 8 个。首次使用需个人接入，默认未知效果需审批。
4. `COMPASS_TOOL_SEARCH_MODE` 支持 `auto`、`off`、`always`。自动连接的直接加载阈值默认为 6 个工具和 16 KiB，分别由 `COMPASS_TOOL_SEARCH_EAGER_LIMIT`、`COMPASS_TOOL_SEARCH_EAGER_BYTES` 控制。出站开关分别为 `COMPASS_MCP_ENFORCE_ALLOWLIST` 和 `COMPASS_MCP_ALLOW_PRIVATE_NETWORK`，默认关闭强制名单并允许内网。部署方可利用允许名单收紧范围。

## 计量口径

个人插件页依据最近探测的外部声明体量预估。检索试测仅筛选本地预览清单。真实运行时以当前场景可见声明和全部延迟候选为分母，按 UTF-8 序列化字节数除以 4 向上取整估算 Token。前缀指纹覆盖初始工具声明和目录摘要，验收另逐字节比较系统消息和声明序列。
