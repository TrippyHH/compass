# 第 17 课 · 混合 Workflow 技术方案（本仓库适配）

> Feature：987 | 有效需求来源：[PRD](../spec/PRD.md) | Profile：standard | 基线：第 16 课 95f31cf / Agent 0003 | 状态：待评审
> 说明：本方案依据给定 PRD 与课程 TECH_DESIGN，按本仓库现有第 16 课架构设计；未使用任何上游仓库代码。

## 需求依据与验收

以 PRD FR-01～FR-11、BR-01～BR-06、NFR-01、AC-01～AC-19 为准。当前 Agent 已有同一 ReAct 循环、Todo、验证、预算、停止与 Retail 只读绑定；本课在其上增加流程编排、资产持久化和执行节点。

## 1. 总体方案

```mermaid
flowchart LR
  Chat["分析 Chat 三预设"] --> Run["Run API / RunControl"]
  Run --> H["HybridWorkflows"]
  H -->|dynamic| JS["Node vm Runner"]
  JS --> P["确定性 SubAgent profiles"]
  P --> R["Retail 只读查询"]
  H -->|budget| F["固定提案节点"]
  H -->|weekly| S["Skill Python 脚本"]
  H --> DB["workflow_asset (Agent 0004)"]
  H --> D["进程内保存邀请"]
  H --> E["compass.execution.node 事件"]
  E --> W["Chat 执行树 / 资产页"]
```

三场景共用 Run 入口、授权上下文、Retail 绑定与终态；动态脚本和复盘脚本只接收本轮显式参数/证据。资产 API 与 UI 只按当前租户/工作区/用户读写。

## 2. 运行与数据

### 2.1 资产表（Agent 0004）

`workflow_asset` 保存源码、入口契约、版本、状态与元数据 revision；唯一键 `(tenant, workspace, owner, runner_api_version, entry_contract, script_sha256)` 实现同源码去重；索引按更新时间/ID 分页。迁移 `0004_workflow_assets.py`；完整/增量 SQL 由 `pnpm db:sql -F agent` 生成。

### 2.2 JS 工作流边界

- 入口契约：`channel_attribution@1`、`channel_overview@1`；输入 `{ baseline, current }`。
- 脚本可 `await agent(profile, input)` 与 `parallel([...])`；无 require/process/网络。
- Node 子进程通过 JSON 行帧与 Agent Host 通信；Host 只注册四个只读 profile，限制源 16 KiB、帧 64 KiB、子任务最多 3 个、执行超时 60 秒。
- Profile 结果写入本次执行的证据表；脚本只返回 `status` 与 `evidenceRefs`，Host 按契约核对证据角色后再生成报告。
- 这是受控课堂 runner，不是第 18 课的完整 QuickJS/Sandbox 安全边界；源码生成能力关闭，进程隔离用于限制误用。

### 2.3 固定提案

直接意图/预设进入 `run_budget`：渠道查询 → 选择下滑最大渠道 → 课堂阈值（下滑 ≥100 元）→ 候选调整额 -50 元、上限 100 元 → `RunWaiting`（`budget_decision`，`wait_id = uuid5(run, ...)`）。预算写入为 0；不满足条件时正常完成并说明原因。

### 2.4 复盘 Skill

`skills/weekly-retail-review/SKILL.md` 约定适用条件、两段单期查询、缺口解释；`scripts/build_weekly_review.py` 负责日期窗口、金额汇总、渠道差额和三段式输出。Host 只传有界结构数据；某周缺数时返回 `needs_data` 并标记周报未完成。

## 3. 契约与接口

| 接口 | 说明 |
| --- | --- |
| `GET /v1/analysis/workflows` | 当前主体资产列表，cursor/limit 20/active_only |
| `GET/PATCH /v1/analysis/workflows/{asset_id}` | 详情/改名/启停；`metadata_revision` 冲突 409 |
| `GET /v1/analysis/workflows/drafts/{draft_id}` | 保存邀请详情（30 分钟） |
| `POST /v1/analysis/workflows/drafts/{draft_id}/confirm` | 仅提交名称，按源码去重保存 |
| `POST /v1/analysis/runs` | 新增可选 `showcase`；沿用 constraints/终止契约 |

SSE 在原 `compass.run@1` 中追加 `execution.node`：节点 id/parent/revision、kind/status、标题/摘要、工作流/子任务、并行调度与时间。终态新增 `waiting`，`completed` 追加 `workflow` 与 `draft`。BFF 生成契约校验后按节点 id 合并。

## 4. 可评审代码设计

```python
class HybridWorkflows:
    async def run_dynamic(self, context, control, periods, *, asset=None, emit=None):
        binding = self.retail.binding_for(context)
        if binding is None: raise WorkflowFlowError("retail_unavailable")
        source = asset.script_source if asset else CHANNEL_ATTRIBUTION_SOURCE
        contract = asset.entry_contract if asset else CHANNEL_ATTRIBUTION
        async def dispatch(profile, value):
            return await profiles.run_profile(run_context, profile, value)
        value = await execute_script(source, periods.as_dict(), dispatch, timeout=...)
        status, report = self._verify(contract, value, run_context)
        draft = self.drafts.offer(...) if new and status == "ok" else None
        return WorkflowOutcome(...)
```

审查问题：确定性 profile 不读取模型，无法验证“模型子任务”的语义；本切片把隔离、证据和并行做好，模型子任务留给后续迭代。

## 5. 风险与取舍

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| Node vm 不是强安全边界 | 恶意脚本可能逃逸 | 仅课堂开关启用；无网络/require/process；第 18 课接 QuickJS/Sandbox |
| 确定性 profile 替代模型 SubAgent | AC-07 的“模型子任务”语义不完整 | 记录偏差；契约、并行、证据和父子节点已按目标实现 |
| Agent 0004 而非课程 0007 | 迁移编号/依赖不同 | 适配当前 head；SQL 与迁移测试同步 |
| 自动复用按关键词启发 | 非模型工具目录选择 | 记录偏差；后续接完整目录/工具注册 |
| 无持久审批/Run 恢复 | AC-04/05 仅等待终态 | 第 19 课承接 |

## 6. 任务

| 任务 | 交付 |
| --- | --- |
| T1 资产与迁移 | ORM、0004、API、drafts、SQL |
| T2 JS Runner 与 profiles | Node runner、帧协议、证据/核验 |
| T3 三场景 | dynamic/budget/weekly + RunWaiting |
| T4 Run 接入 | executor showcase、SSE execution.node |
| T5 Chat/资产页 | 三预设、保存/等待卡、执行树、Workflow 页 |
| T6 验证 | 单测、API、Web、构建 |
