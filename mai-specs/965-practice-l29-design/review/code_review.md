# 第 29 课代码评审

[简报](../BRIEF.md) · [设计评审](design_review.md) · [实现记录](../IMPLEMENTATION.md) · [业务验收](../test/ACCEPTANCE_REPORT.md)

## 结论与比较范围

2026-12-29 复核结论为建议合并到个人练习分支。本课 AC-01 至 AC-06 的工程门禁与分层业务验证通过，未发现未关闭的 P0、P1 问题。

对比个人 `practice/L28@98f4292296be03cc7e5b4a5cc21a92edc0ed9330` 与 `practice/L29` 暂存的 115 个工程文件。范围为 `.gitignore`、`apps`、`contracts`、`deploy`、`uv.lock`。上述路径的 `git diff --cached --binary 98f4292 -- …` 输出 SHA-256 为 `3e3ac33041123bdcbbb8befafc4546e3118a78948c17c7672bdff75501511247`。验证树为 `34b738ce089aa8701557fcb80af784a9bde7f8fe`。门禁运行后仅收尾本课档案与路线图。未包括学习笔记和 Next.js 自动改写的类型引用。官方输入限制在 PRD 和设计目录，工程实现按个人 L28 的运行、数据库、权限及工具装配链路编写。

## 已关闭的问题

| 级别与位置 | 触发、影响与修改 | 复验 |
| --- | --- | --- |
| P0 · [技能挂载目录](../../../deploy/sandbox/ganesha.py#L47) 与 [镜像](../../../deploy/containers/agent.Dockerfile#L23) | 新卷在非特权 Agent 下无法写入，发布可见但容器无法读取相应代次。初始化独立卷目录时设置 UID 10001，沙箱只读导出，临时工作卷另行清理。 | 4 进程竞争物化，真实计算、采集与清理容器，6 次修改返回 EROFS。 |
| P1 · [工具结果](../../../apps/agent/src/compass_agent/tools/result_store.py#L164) | 原有通用压缩在返回技能主干时截掉规程。将已通过发布长度门禁的 `load_skill` 与普通大结果分开处理。 | 真实工作步的主干和手册可见，重复读取返回已读，前缀保持一致。 |
| P1 · [回放](../../../apps/agent/src/compass_agent/context_runtime/model_step.py#L405) 与 [权限交集](../../../apps/agent/src/compass_agent/skills/runtime.py#L135) | 审批后重建有丢失手选预载与可用工具顺序的风险。保存并恢复首次工具集，按技能声明的能力重新校验，不因新获权限扩大本次授权。 | 旧代次审批恢复、不同工作区、普通成员伪造筛选、财务域工具上限与绕过菜单直提均复验通过。 |
| P1 · [数据库校验](../../../apps/agent/scripts/database.py#L267) | 最初用新实体比对历史库时误判旧版本缺字段。将插件和技能字段、索引、约束分别按引入版本判断。恢复夹具从旧连接升级，避免把新连接默认值误当迁移结果。 | 数据库和观测集成 15 项通过。附加旧行验证分别经原生和区间 SQL 通过。 |
| P1 · [窄屏菜单与预览](../../../apps/web/src/components/analysis-skills.css#L28) | 390px 的页面宽度无溢出，但菜单内部快捷键、CSV 数值和观测标签有截断。允许换行，保留快捷键宽度，表格适应容器并支持键盘聚焦，观测导航换行。 | Chromium 两种宽度 16 项通过，增加内部宽度和完整可见断言。 |

## 权限与交付核查

- [发布解析器](../../../apps/agent/src/compass_agent/skills/package.py#L68) 拒绝目录命名空间伪装、重复字段、越界路径、未知工具和循环引用。[清理器](../../../apps/agent/src/compass_agent/skills/bundle_sync.py#L82) 只处理当前分区完整代次并保留非终态运行。
- [宿主接收](../../../apps/agent/src/compass_agent/tools/dispatcher.py#L498) 预检文件后登记。[持久化](../../../apps/agent/src/compass_agent/runtime/resources.py#L48) 在锁内核对运行、执行轮次、摘要与总量。真实沙箱生成的四份文件均有来源引用，版本变化后四份读取全部拒绝。前端再次比对长度与摘要。
- [观测查询](../../../apps/agent/src/compass_agent/context_ops/queries.py#L36) 在聚合前按工作区和成员授权过滤。既有快照和无技能历史继续使用原路径。评测包、样例与答案留在测试侧，打包隔离和契约生成均通过。

## 检查边界

全仓检查 16/16、构建 6/6、专用库迁移与重复播种、真实服务冒烟均通过。默认跳过的 8 项 PostgreSQL 提示词测试单独启用后通过。缺少本机 Hook 配置的 13 项可选工具测试未执行。构建和浏览器运行期间 Next.js 16.4.1 输出了依赖升级提示，本课未变更框架版本。模型使用可复验的受控决策，未验证外部供应商的自然触发率或真实账单，估算 Token 口径及样本差异见[评测报告](../test/SKILL_EVAL.md)。
