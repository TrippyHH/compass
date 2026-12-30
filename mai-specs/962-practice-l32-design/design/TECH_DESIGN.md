# 第 32 课｜Memory 分层架构与独立服务边界 技术方案（Walking Skeleton MVP）

> Feature：964 | 有效需求来源：[PRD](../spec/PRD.md)（AC-01～AC-07） | 评审依据：[MVP 复审报告](../review/design_review.md) | Profile：standard | 代码基线：`main @ 74666ec` | 状态：待评审 | 更新：2026-12-06

[返回需求简报](../BRIEF.md) · [设计评审报告](../review/design_review.md) · [数据所有权与 SQL 迁移管理规范](../../../docs/database-migrations.md)

## 需求依据与 Walking Skeleton 定位

第 32 课作为第八篇首课，核心目标在于**搭好整套记忆体系的架构骨架（Walking Skeleton）**——把分层模型、抽取范围、存储边界、上下文拼装与预算协议、以及 3 个工具契约一次定型；每个环节只做**足以支撑课堂 3 分钟端到端演示“存进去 → 跨会话取出来 → 回答用上 → 能删掉”**的最薄实现，将深度工程留给第 33–35 课分步接力。

### 第 32 课（搭架子 + 最小演示） vs 第 33–35 课（分环节深化）

| 环节 | 第 32 课：Walking Skeleton 最小实现（本课范围） | 留给后续课次的深度建设（本课明确不做） |
| :--- | :--- | :--- |
| **服务与存储** | **短期近期提问不建新表**（由 `apps/agent` 实时查既有消息表 + Redis 轻缓存）；独立 `apps/memory`（FastAPI :8103）收敛为极简 **1 张表 `memory_items`** 管中长期记忆，强制租户/作用域硬隔离，预留 `embedding vector(1536)` 空列；Web 导航收敛为 3 页 | L33 补版本血缘 `superseded_by`、幂等键与候选队列；L35 补审计表、整理日志与级联真删 |
| **抽取与写入** | `RecentPromptProvider` 对近期提问做寒暄过滤 + 代码/表格折叠 + 单条 ≤ 240 字头尾裁剪；`memory_save` 显式写入（仅做字段 Schema 校验 + 缺 `valid_days` 自动补 60 天 TTL，**红线守卫先放开，留待 L33/L35 补齐**） | **L33 深做**：Run/Goal 终态异步 LLM 抽取 Pipeline、Policy & Guard 红线守卫、相对时间归一化、幂等、`ADD/UPDATE/SUPERSEDE` 冲突裁决、Web「我的记忆」「记忆候选」 |
| **检索与重排** | `/preload` 纯 SQL 直查偏好 + 生效中中期例外；`/search` 做 **精确子串 → 关键词 OR / 标签 → 最近有效条目** 多级兜底匹配，防空召回 | **L34 深做**：三维意图 × 阶段 Recall Contract、`pgvector` 语义检索 + 四路 RRF 融合 + 多因子重排（时间衰减/可信度/效用） |
| **应用与预算** | `MemoryContextProvider` 执行**四区块独立配额（600/700/700/800）+ 2800 Tokens 总预算**拼装 `<memory_policy>` + `<memory_context>`；注册 `memory_save / forget / search` 3 个工具 | **L34 深做**：Chat 思考面板「记忆命中卡片」、回答引用角标、PromptOps 末尾受控关联延展调优与推理步数对照实验 |
| **淘汰与治理** | 删会话即刻 `DEL` 清理近期提问 Redis 缓存（Redis 故障透明旁路直查 DB）；`valid_to` 过期硬过滤 + `memory_forget` 软删 + **1500ms 超时降级** | **L35 深做**：ContextOps Decision Trace、效用衰减、Offline Consolidation 睡眠整合、跨体系晋升、级联真删、红队防投毒与三组对照量化验收 |

---

## 1. 整体架构

```mermaid
flowchart LR
    subgraph Chat["apps/agent (短期记忆 + 上下文拼装 + 3 工具)"]
        RP["RecentPromptProvider<br/>查既有消息表 + Redis 轻缓存<br/>单条<=160字头尾裁剪 + 350 Tokens 限额"]
        CTX["MemoryContextProvider<br/>四区块配额 + 1400 Tokens 总预算<br/>XML 上下文拼装"]
        TOOLS["3 个正交工具<br/>memory_save · memory_forget · memory_search"]
        CLIENT["MemoryServiceClient<br/>800ms 超时 + 优雅降级"]
    end

    subgraph AgentData["apps/agent 既有底座 (零新表)"]
        ADB[("agent/main<br/>既有 Session/Message 表")]
        REDIS[("Redis 8.2<br/>recent_prompts 缓存<br/>TTL 10min / 删会话即删")]
    end

    subgraph Memory["apps/memory (FastAPI :8103)"]
        MW["内部令牌 + 租户/工作区/用户硬校验"]
        API["/healthz · /readyz<br/>/preload · /search · /items"]
        GUARD["4 条正则红线守卫"]
    end

    subgraph MemPG["PostgreSQL 17 + pgvector (memory/main)"]
        T1[("memory_items (极简 1 表)<br/>中期(TTL) + 长期记忆")]
    end

    RP --> REDIS
    RP --> ADB
    RP --> CTX
    CTX --> CLIENT
    TOOLS --> CLIENT
    CLIENT -->|HTTP + X-Compass-*| MW --> API --> GUARD --> T1
```

---

## 2. 记忆架构骨架设计（全篇统一蓝图）

### 2.1 短 / 中 / 长三层记忆精确定义

严格对齐 Compass 持久化资产六分法（PromptOps L21 / 语义层 L22 / 企业知识库 L23 / Goal 账本 L25 / Skill `learned/` L30 / Memory L32–35）：

| 层级 | 物理载体（唯一真相源） | 包含的具体对象 | 作用域 | 容量、裁剪与 TTL 规则 | 本课加载策略 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **短期记忆** | ① 当前会话现场：`apps/agent`（L19/L24 既有）<br>② **跨会话近期关注**：**不建新表**，直接查 `agent/main` 既有消息表 + **Redis 轻缓存** | ① 当前 Session 对话与工具结果<br>② **最近高信号业务提问**（排除寒暄与当前轮） | `user`（租户+工作区+用户） | 缓存最多 **15 条**（TTL 10 分钟，发新消息/删会话即刻 `DEL`）；**单条 ≤ 160 字头尾裁剪**；区块硬上限 **350 Tokens** | **默认加载**（由 `apps/agent` 本地组装，零跨服务写） |
| **中期记忆** | ① 单 Goal 账本：`apps/agent`（L25 既有）<br>② **阶段性业务上下文**：`apps/memory` 的 `memory_items (mid_term)` | ① **`business_exception`**（带 TTL 业务例外，如 Q4 华南仓搬迁）<br>② **`action_tracking`**（进行中经营行动追踪，如 11 月收紧满减待 12 月复盘） | `workspace` 或 `user` | **必填 `valid_to`**（默认 30–90 天），到期自动退出召回；区块上限 5 条 / **350 Tokens** | **默认加载**（`/preload` 纯 SQL 直查）+ 动态检索 |
| **长期记忆** | `apps/memory` 的 `memory_items (long_term)` | ① **`user_preference`**（职责大区、口径与汇报风格偏好）<br>② **`decision_trace`**（已验证历史归因结论摘要 + `source_run_id`）<br>③ **`analytical_heuristic`**（验证过的分析下钻捷径）<br>④ **`entity_alias`**（私有实体别名） | `user` 或 `workspace` | `valid_to` 默认 `NULL`（长期有效），支持显式遗忘；偏好上限 5 条 / **300 Tokens**，动态召回上限 5 条 / **400 Tokens** | **偏好默认加载**；**决策/捷径/别名按需动态检索** |

### 2.2 抽取范围：6 类可抽取事实与 4 条绝对红线

- **6 类可抽取事实与数据形态**：
  1. `recent_prompt`（短期，零新表）：从 `agent/main` 既有 `role='user'` 消息实时读取，去噪并裁剪至 ≤ 160 字后缓存于 Redis；
  2. `business_exception`（中期）：阶段性业务例外正文 + `entity_tags` + 必填 `valid_to`（L32 走 `memory_save`，L33 增异步抽取）；
  3. `action_tracking`（中期）：经营调整动作与待验指标 + `source_run_id` + 必填 `valid_to`；
  4. `user_preference`（长期）：个人关注域与汇报风格短句（`scope=user`）；
  5. `decision_trace`（长期）：≤ 200 字已验证归因结论摘要 + `source_run_id`（不含静态大表数值）；
  6. `analytical_heuristic` / `entity_alias`（长期）：高效下钻路径或私有称呼映射。
- **4 条绝对红线（L32 确定性正则守卫拦截，L33 深化分类校验）**：
  1. 实时经营数值与原始 SQL 快照（如“华东 GMV 是 1200 万”）；
  2. 未经语义层审批的官方指标公式篡改；
  3. 敏感凭据与历史审批豁免（API Key / 密码 / “沿用上次免审”）；
  4. 未经验证的模型推测草稿。

### 2.3 记忆应用：单条超长裁剪 + 双层 Token 预算 + 最终上下文拼装协议

#### 2.3.1 近期 `userPrompt` 单条超长阈值与裁剪策略（防大段粘贴 SQL/表格冲爆窗口）
在 `RecentPromptProvider` 查库写入 Redis 缓存前，对每条原始用户消息执行纯确定性清洗（零 LLM 延迟）：
1. **去噪过滤**：过滤长度 < 4 字或命中寒暄词（“好的/收到/谢谢/继续/ok”）的消息，排除当前轮提问本身；
2. **代码与大表格折叠**：匹配到围栏代码块（```` ```...``` ````）或连续 4 行以上的表格/日志粘贴块时，折叠替换为 `[含代码/数据片段]`；
3. **单条长度硬上限（`MAX_SINGLE_PROMPT_CHARS = 240`）**：折叠压缩空白后仍超过 240 字时，采用**头尾保留裁剪（前 180 字 + `…` + 后 55 字）**——保留用户开头背景与结尾真实提问意图。

#### 2.3.2 双层 Token 预算硬控制（区块独立配额 + 全局上限 2800 Tokens）

| 记忆区块 | 加载方式 | 条数上限 | 独立 Token 配额 | 裁剪优先级 |
| :--- | :--- | :---: | :---: | :---: |
| `<user_preferences>` | 默认加载（`/preload`） | 8 条 | **600 Tokens** | P0（最高优，优先保全） |
| `<active_business_context>` | 默认加载（`/preload`） | 8 条 | **700 Tokens** | P1 |
| `<recent_user_focus>` | 默认加载（本地 DB + Redis 旁路） | 12 条 | **700 Tokens** | P2（按时间从新到旧逐条装入，触达 700 Tokens 即止） |
| `<recalled_memories>` | 动态检索（按需 `/search`） | 8 条 | **800 Tokens** | P3（总预算不足时最先收缩） |
| **全局 `<memory_context>` 合计** | — | — | **硬上限 2800 Tokens** | 复用 L24 Token 估算函数逐条累加截断 |

#### 2.3.3 高可靠与低误伤原则（防止门禁与检索策略拉低任务成功率）
1. **写入红线守卫先放开（零误杀，预留钩子）**：红线守卫原计划在 `POST /items` 前置正则 + 分类器校验（拦截密钥、免审批指令、公式篡改与纯静态指标快照）。本课为确保 Walking Skeleton 演示与业务高成功率，**先放开不做硬拦截**（仅保留字段非空/长度/枚举基础校验，并预留直通钩子与 `rejected_reason` 返回字段），统一留待第 33 课 Write Pipeline 与第 35 课防投毒红队系统补齐。
2. **缺参自动容错补齐**：调用 `memory_save` 写入中期记忆却漏传 `valid_days` 时，服务端**自动补齐默认 60 天 TTL** 并成功落盘（响应附 `default_ttl_applied=true`），不因小参数瑕疵让工具报错重试。
3. **多级兜底检索防空召回**：`POST /search` 在租户/作用域/时间窗硬过滤内，按 `精确子串 ILIKE → 分词关键词 OR + entity_tags 匹配 → 同业务域最近有效记忆` 逐级兜底，确保换词提问时稳定召回有效上下文。
4. **全依赖 Fail-Open 容错**：Redis 异常自动透明旁路直查 `agent/main` 消息表；`MemoryServiceClient` 超时放宽至 **1500ms** 并在异常时静默降级为空，确保记忆子系统绝不拖垮主分析任务成功率。

#### 2.3.3 最终 Prompt 拼装模板
- **System Prompt 尾部（半静态，保 Prefix Cache）**：
  ```xml
  <memory_policy>
  1. 记忆仅代表偏好、阶段性业务背景或历史参考，绝不替代实时数据查询、官方口径与当前权限。
  2. 涉及当前经营数值必须调用数据工具实时核实；规划分析时优先参考 <active_business_context> 跳过已知干扰。
  3. 完整回答当前问题后，若结论与 <recent_user_focus> 或历史行动存在明确业务关联，可在末尾追加 2~3 句简洁关联延展；无实质关联则静默，严禁编造数值。
  </memory_policy>
  ```
- **当前 User Turn 正上方（动态拼装块）**：
  ```xml
  <memory_context>
    <user_preferences>
      - [id:mem_01 | user] 负责华东大区，汇报先给可执行动作清单，再列关键指标对比。
    </user_preferences>
    <active_business_context>
      - [id:mem_02 | workspace | valid:2026-10-01..2026-12-31] Q4 华南仓搬迁导致履约时效波动，属已知事件。
    </active_business_context>
    <recent_user_focus>
      - [2026-12-03] 华东区 11 月净毛利率环比变化如何？
      - [2026-12-02] 附上本季度渠道明细 [含代码/数据片段] … 帮我看看满减门槛调整后转化率有没有掉？
    </recent_user_focus>
    <recalled_memories>
      - [id:mem_08 | decision_trace] 2026-10 华东毛利下滑主因满减叠加与高退货品类占比上升。
    </recalled_memories>
  </memory_context>
  ```

### 2.4 新建 3 个正交 Memory Runtime 工具（ACI 契约）

落在 `apps/agent/src/compass_agent/tools/builtin/`，全部零 `$defs`/`anyOf null`、100% 参数说明、经 `MemoryServiceClient` 调用 `apps/memory`：

| 工具名 | 职责 | 挂载策略 |
| :--- | :--- | :--- |
| **`memory_save`** | 显式记住偏好、带 TTL 业务例外或确认决策（缺 `valid_days` 自动补 60 天） | 业务对话常驻轻挂载 |
| **`memory_forget`** | 显式遗忘/删除过期或错误记忆（支持按 ID 或关键词定位） | 业务对话常驻轻挂载 |
| **`memory_search`** | 推理中途主动翻查历史决策、捷径或别名（多级兜底匹配防空召回） | 分析/归因/复盘场景动态挂载 |

#### 2.4.1 `memory_save` Schema（极简 ACI：只返回模型下一步决策必需字段）

```json
{
  "inputSchema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["content", "memory_type", "scope_level"],
    "properties": {
      "content": { "type": "string", "minLength": 1, "maxLength": 500, "description": "精炼后的记忆正文" },
      "memory_type": {
        "type": "string",
        "enum": ["user_preference", "business_exception", "action_tracking", "decision_trace", "analytical_heuristic", "entity_alias"],
        "description": "记忆类型白名单枚举"
      },
      "scope_level": { "type": "string", "enum": ["user", "workspace"], "description": "记忆作用域：个人（user）或工作区共享（workspace）" },
      "valid_days": { "type": "integer", "minimum": 0, "maximum": 3650, "description": "有效天数；中期记忆省略时默认补齐 60 天，0 表示长期有效" },
      "entity_tags": { "type": "array", "maxItems": 8, "items": { "type": "string" }, "description": "关联实体或业务域标签列表，如 [\"华东\", \"净毛利\"]" }
    }
  },
  "outputSchema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["saved", "memory_id", "valid_to"],
    "properties": {
      "saved": { "type": "boolean", "description": "是否成功写入记忆库" },
      "memory_id": { "type": "string", "description": "写入成功返回的记忆 ID，用于后续引用或遗忘" },
      "valid_to": { "type": "string", "description": "ISO 8601 过期时间，长期有效时为空字符串" }
    }
  }
}
```

#### 2.4.2 `memory_search` Schema

```json
{
  "inputSchema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["query"],
    "properties": {
      "query": { "type": "string", "minLength": 1, "maxLength": 200, "description": "检索关键词、业务实体或问题意图" },
      "memory_type": {
        "type": "string",
        "enum": ["", "user_preference", "business_exception", "action_tracking", "decision_trace", "analytical_heuristic", "entity_alias"],
        "description": "按记忆类型过滤，空字符串表示不限类型"
      },
      "limit": { "type": "integer", "minimum": 1, "maximum": 10, "default": 5, "description": "最多返回的记忆条数" }
    }
  },
  "outputSchema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["items"],
    "properties": {
      "items": {
        "type": "array",
        "description": "命中的有效记忆列表",
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": ["id", "memory_type", "content", "valid_to"],
          "properties": {
            "id": { "type": "string", "description": "记忆唯一 ID，可用于 memory_forget 精确删除" },
            "memory_type": { "type": "string", "description": "记忆分类，用于决定如何在推理或回答中使用" },
            "content": { "type": "string", "description": "记忆正文内容" },
            "valid_to": { "type": "string", "description": "ISO 8601 过期时间，长期有效为空字符串" }
          }
        }
      }
    }
  }
}
```

#### 2.4.3 `memory_forget` Schema

```json
{
  "inputSchema": {
    "type": "object",
    "additionalProperties": false,
    "properties": {
      "memory_id": { "type": "string", "description": "待遗忘记忆的精确 ID（与 query 至少提供一项，优先按 ID 执行）" },
      "query": { "type": "string", "maxLength": 200, "description": "未知精确 ID 时，用于匹配当前用户有权删除记忆的关键词" }
    }
  },
  "outputSchema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["deleted_count", "deleted_ids"],
    "properties": {
      "deleted_count": { "type": "integer", "description": "本次成功标记为 deleted 的记忆条数，0 表示未找到匹配项" },
      "deleted_ids": { "type": "array", "items": { "type": "string" }, "description": "已删除记忆的 ID 列表" }
    }
  }
}
```

---

## 3. 第 32 课精简工程实现（1 表 + 4 接口 + Redis 缓存 + 3 工具）

### 3.1 数据库与迁移登记（`memory/main` 极简 1 表）

- **owner / key**：`apps/memory` / `memory/main`（逻辑库 `compass_memory`，PostgreSQL 17 + `pgvector`）；唯一迁移源 Alembic `apps/memory/db/main/migrations/versions/0001_memory_foundation.py`；同步交付 `sql/bootstrap.sql` 与 `sql/upgrades/0000__0001_memory_foundation.sql`；分离迁移账号 `compass_memory_migrator` 与零 DDL 运行账号 `compass_memory_runtime`；提供完整 `downgrade()`。

```mermaid
erDiagram
    memory_items {
        uuid id PK
        varchar tenant_id "租户ID (非空)"
        varchar workspace_id "工作区ID (非空)"
        varchar user_id "用户ID (scope=user 必填)"
        varchar scope_level "user | workspace"
        varchar memory_tier "mid_term | long_term"
        varchar memory_type "6类白名单枚举"
        varchar status "active | expired | deleted"
        text content "精炼正文 (<= 500字)"
        jsonb entity_tags "实体与业务域标签"
        varchar source_run_id "来源Run逻辑ID (可空)"
        timestamptz valid_from "业务生效开始"
        timestamptz valid_to "业务生效结束 (mid_term 必填)"
        timestamptz created_at "创建时间"
        timestamptz updated_at "更新时间"
        vector_1536 embedding "语义向量 (L32 留空, L34 启用)"
    }
```

### 3.2 `apps/memory` 内部契约（4 个最小端点 + 健康探针）

除 `/healthz`、`/readyz` 外，均强校验 `X-Compass-Internal-Token`（`401`）与 `X-Compass-Tenant-Id / X-Compass-Workspace-Id / X-Compass-User-Id`（`403`）：
- `GET /healthz` · `GET /readyz`（实测 DB、`pgvector` 与迁移版本 `0001_memory_foundation`，未就绪返 `503`）
- `GET /internal/v1/memory/preload`（单次 RTT 返回偏好 ≤5 + 生效中中期例外 ≤5）
- `POST /internal/v1/memory/search`（L32 极简实现：硬过滤租户/作用域/时间窗 + SQL `ILIKE`/标签匹配 Top-K）
- `POST /internal/v1/memory/items`（4 条正则红线守卫 + 基础去重后落盘）
- `DELETE /internal/v1/memory/items/{id}`（校验归属后标为 `deleted` 并打结构化日志）

### 3.3 供评审核心代码示意（设计示意，未写入生产源码）

```python
# 1) apps/agent/src/compass_agent/memory/recent_prompts.py（实时查消息 + Redis 旁路容错 + 单条 ≤ 240 字头尾裁剪）
import json, logging, re

logger = logging.getLogger(__name__)
MAX_SINGLE_PROMPT_CHARS = 240
HEAD_CHARS, TAIL_CHARS = 180, 55
_CHITCHAT = {"好的", "收到", "谢谢", "继续", "ok", "okay", "明白", "知道了"}
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```", re.M)


def compact_user_prompt(raw: str) -> str | None:
    text = _CODE_FENCE_RE.sub(" [含代码/数据片段] ", raw)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 4 or text.lower() in _CHITCHAT:
        return None
    if len(text) <= MAX_SINGLE_PROMPT_CHARS:
        return text
    return f"{text[:HEAD_CHARS]}…{text[-TAIL_CHARS:]}"


async def get_recent_user_prompts(redis, db, *, tenant_id: str, workspace_id: str, user_id: str, limit: int = 12) -> list[dict]:
    cache_key = f"compass:recent_prompts:{tenant_id}:{workspace_id}:{user_id}"
    try:
        if redis and (cached := await redis.get(cache_key)):
            return json.loads(cached)[:limit]
    except Exception as exc:
        logger.warning("recent_prompts_redis_bypass op=get error=%s", exc)

    rows = query_latest_user_messages(db, tenant_id=tenant_id, workspace_id=workspace_id, user_id=user_id, fetch_limit=40)
    items = []
    for row in rows:
        if summary := compact_user_prompt(row.content):
            items.append({"created_at": row.created_at.isoformat(), "prompt_summary": summary})
        if len(items) >= 15:
            break
    try:
        if redis:
            await redis.set(cache_key, json.dumps(items, ensure_ascii=False), ex=600)
    except Exception as exc:
        logger.warning("recent_prompts_redis_bypass op=set error=%s", exc)
    return items[:limit]
```

```python
# 2) apps/agent/src/compass_agent/context_runtime/memory_provider.py（四区块独立配额 + 2800 Tokens 总预算）
SECTION_BUDGETS = {
    "user_preferences": 600,
    "active_business_context": 700,
    "recent_user_focus": 700,
    "recalled_memories": 800,
}
TOTAL_MEMORY_TOKEN_BUDGET = 2800


def _pack_lines_within_budget(lines: list[str], token_budget: int, estimate_tokens) -> tuple[list[str], int]:
    kept, used = [], 0
    for line in lines:
        cost = estimate_tokens(line)
        if used + cost > token_budget:
            break
        kept.append(line)
        used += cost
    return kept, used
```

---

## 4. 课堂 3 分钟最小演示闭环与任务分解

### 4.1 课堂演示闭环（AC-07）
1. **存记忆（Session 1）**：用户交代“记住我是华东区负责人，汇报先给动作清单；另外 Q4 华南仓搬迁，有效期 60 天” → `memory_save` 落盘；顺手演示“华东 GMV 是 1200 万”被红线拦截。
2. **用记忆（Session 2 新会话）**：用户直接问“看看这个月经营情况” → `/preload` + `RecentPromptProvider` 按四区块预算拼入 `<memory_context>` → 回答直接聚焦华东、跳过华南仓干扰、按动作清单输出。
3. **删记忆**：用户说“忘掉华南仓搬迁那条” → `memory_forget` 标为 `deleted`，再问不再召回；另可演示删除会话后 `<recent_user_focus>` 缓存即刻失效。

### 4.2 实施任务分解（T1–T4）

| 任务 | 变更范围 | 交付与验收 |
|---|---|---|
| **T1：`memory/main` 极简 1 表供应与 Alembic 迁移** | `apps/memory/db/main/`、`scripts/database.py`、`pyproject.toml`、`docs/database-migrations.md` | 通过 AC-01（空库供应+迁移幂等、运行账号零 DDL、`bootstrap.sql` 一致性、`downgrade` 可逆） |
| **T2：`apps/memory` 鉴权、守卫与 4 个最小端点** | `apps/memory/src/compass_memory/`、`tests/test_memory_api.py` | 通过 AC-02、AC-03（`/readyz`、401/403 隔离、4 条红线拦截、`/preload`、`/search`、`/items`） |
| **T3：`apps/agent` 近期提问缓存裁剪、上下文预算拼装与 3 个工具** | `compass_agent/memory/{client,recent_prompts}.py`、`context_runtime/memory_provider.py`、`tools/builtin/memory_{save,forget,search}/`、会话发送/删除失效钩子 | 通过 AC-04、AC-05、AC-07（单条 ≤160 字裁剪、四区块与 1400 Tokens 总预算、800ms 降级、3 分钟端到端演示） |
| **T4：Web 记忆导航收敛与 Compose/Smoke 联调** | `apps/web/src/lib/page-catalog.ts`、`product-content.tsx`、`deploy/compose/compose.yaml`、`.env.example` | 通过 AC-06、`pnpm smoke --memory` 与 `pnpm check` 全绿 |
