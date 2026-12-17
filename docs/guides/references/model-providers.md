# 模型接入与成本控制

第 11～36 课按实际联调任务选择模型。首次接入先验证一个生成模型，后续需要分类、向量检索或评测时再补配置。已有工程先核对当前版本支持的配置项和绑定方式。

> 配合阅读：[学员逐课跟随开发总指南](../README.md) · [第 14 课完成版环境参考](../pre-lesson-14-setup.md)

---

## 一、常用的四类模型角色

随着课次推进，Compass 会用到以下 4 类模型角色；**不需要一开始全部配齐**，按当前学习进度逐步按需接入即可：

| 模型角色                                | 必填阶段                   | 职责说明                                                                                                                             | 最低配齐方案                                                                     |
| --------------------------------------- | -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------- |
| **1. 主推理 / 工具调用模型（Pro）**     | 第 11 课起，真实对话时使用 | 负责业务问答、多轮 Tool Calling、SQL/Python 分析、规划、子任务与 Skill 执行。须稳定支持 **Function Calling（Tools）** 与结构化输出。 | 先用一个支持工具调用的生成模型跑通对话。                                         |
| **2. 轻量分类 / 闲聊模型（Flash）**     | 第 12 课起，按路由需要     | 负责两级意图分类、闲聊分流引导、会话语义标题生成等轻量任务，追求低时延与低成本。                                                     | 预算或账号有限时，可直接复用到主模型的 Provider UUID。                           |
| **3. 独立决策模型（JEV / System One）** | 第 12 课（**可选**）       | 演示 System One 快速意图分类与 Flash 兜底链路。                                                                                      | 没有该类账号时，在 `.env` 将 `COMPASS_ROUTING_MODE` 设为 `flash_only` 即可跳过。 |
| **4. 知识库向量模型（Embedding）**      | 第 23 课起（**按需**）     | 为企业知识库分段与用户提问生成 1024 维 `text-embedding-3-small` 向量，实现混合检索（`hybrid`）。                                     | 未配置时系统不会报错，检索自动回退为纯词法检索（`lexical`）。                    |

---

## 二、供应商接入统一规则

Compass 的生成模型统一复用锁定版 LiteLLM Core 协议，在 Web「**平台管理 → Agent 与模型**」（`/platform/models`）录入管理；所有 API Key 与连接参数均由 Agent 使用 `COMPASS_MODEL_ENCRYPTION_KEY`（Fernet）加密入库，只写不回显。

### 规则 1：模型标识遵循 LiteLLM `provider/model` 格式

- 添加 Provider 时，可直接从内置目录选择预设，也可以手工输入任意 `provider/model` 标识（无型号白名单限制），例如：`deepseek/deepseek-chat`、`openai/gpt-4.1-mini`、`anthropic/claude-sonnet-4-5`、`gemini/gemini-2.5-pro`、`openrouter/openai/gpt-4.1-mini`。
- **接入第三方 OpenAI 兼容网关 / 阿里云百炼兼容端点时**：统一以 `openai/<远端实际模型名>` 填写模型标识，并在 Base URL 填入该网关的 `/v1` 兼容地址，LiteLLM 会按标准 OpenAI Chat Completions 协议发送请求。

### 规则 2：自定义 Base URL 必须满足 HTTPS Origin 安全白名单

Agent 的 `models/validation.py` 对自定义 Base URL 执行严格校验：

1. **留空 Base URL**：使用 LiteLLM SDK 官方默认端点，无需配置白名单。
2. **填写自定义 Base URL**：
   - 仅允许 `https://` 协议（拒绝 `http://`、`localhost`、`*.localhost`、`127.0.0.1` 以及 `10.x` / `172.16-31.x` / `192.168.x` 等非公网 IP）。
   - 必须把精确的 Origin（格式为 `https://<hostname>` 或非 443 端口 `https://<hostname>:<port>`，**不带 `/v1` 等路径，不带末尾斜杠**）添加到根 `.env` 的 `COMPASS_MODEL_ALLOWED_ORIGINS`（多个用英文逗号分隔），**保存后重启 Agent**。
   - **决策模型特例**：`aliyun/...`、`typesafe/...`、`systemone/...` 使用 `SystemOneDecisionAdapter`，适配器会自动在 Base URL 后追加 `/systemone`；填写 Base URL 时结尾**不要自己加 `/systemone`**，否则校验拒绝。

### 规则 3：高级连接参数（`connection_params` JSON）边界

对于 Azure OpenAI、AWS Bedrock、Google Vertex AI 或需要自定义请求头的网关，可在添加/编辑弹窗展开「供应商连接参数」填写 JSON（上限 32 KiB），支持字段例如：`api_version`、`aws_region_name`、`aws_access_key_id`、`aws_secret_access_key`、`vertex_project`、`vertex_location`、`vertex_credentials`、`default_headers`、`extra_headers`。

以下由 Compass 应用层统一管控的保留字段禁止写入 `connection_params`（写入会返回 `validation_failed`）：`model`、`custom_llm_provider`、`api_key`、`api_base`、`base_url`、`timeout`、`request_timeout`、`stream_timeout`、`max_retries`、`num_retries`、`drop_params`。

---

## 三、供应商配置示例（按当前版本和账号核对）

> 下表中的具体模型型号请以各供应商当前账号已开通的实际 Model ID 为准。

| 供应商 / 场景                           | 平台管理「模型标识」示例                                                                                             | Base URL 填法                                                                                               | `.env` 需在 `COMPASS_MODEL_ALLOWED_ORIGINS` 中包含  | 备注                                                                            |
| --------------------------------------- | -------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------- | ------------------------------------------------------------------------------- |
| **DeepSeek 官方**                       | `deepseek/deepseek-chat`<br>`deepseek/deepseek-reasoner`<br>（或预设 `deepseek/deepseek-v4-pro` / `deepseek-flash`） | 留空，或填 `https://api.deepseek.com`                                                                       | `https://api.deepseek.com`（默认已包含）            | 性价比高，适合作为日常联调主力。                                                |
| **OpenAI 官方**                         | `openai/gpt-4.1`<br>`openai/gpt-4.1-mini`                                                                            | 留空，或填 `https://api.openai.com/v1`                                                                      | `https://api.openai.com`                            | 原生支持 Tool Calling 与第 23 课 `text-embedding-3-small` 向量接口。            |
| **阿里云百炼（DashScope OpenAI 兼容）** | `openai/qwen-plus`<br>`openai/qwen-max`<br>`openai/qwen-turbo`                                                       | `https://dashscope.aliyuncs.com/compatible-mode/v1`                                                         | `https://dashscope.aliyuncs.com`                    | 国内直连稳定；也可按 LiteLLM 文档使用原生 `dashscope/<model>`。                 |
| **OpenRouter**                          | `openrouter/openai/gpt-4.1-mini`<br>`openrouter/anthropic/claude-sonnet-4`                                           | 留空（走 SDK 默认），或按兼容模式用 `openai/<model>` + `https://openrouter.ai/api/v1`                       | 如显式填 Base URL，加 `https://openrouter.ai`       | 一个账号即可切换多家模型，适合横向对比。                                        |
| **合规第三方 OpenAI 兼容中转网关**      | `openai/<网关支持的模型名>`                                                                                          | `https://<你的网关域名>/v1`                                                                                 | `https://<你的网关域名>`                            | 必须为公网 HTTPS；如需额外请求头可写入 `connection_params` 的 `extra_headers`。 |
| **Anthropic / Gemini 官方**             | `anthropic/<claude-model>`<br>`gemini/<gemini-model>`                                                                | 留空（走 SDK 默认）                                                                                         | 使用默认端点时无需追加                              | 若经代理域名转发，将代理 `https://<域名>` 加入白名单。                          |
| **Azure / Bedrock / Vertex**            | `azure/<deployment>`<br>`bedrock/<model>`<br>`vertex_ai/<model>`                                                     | Azure 填 `https://<resource>.openai.azure.com`；Bedrock/Vertex 可留空                                       | Azure 需加 `https://<resource>.openai.azure.com`    | 区域、版本与云凭据写入「供应商连接参数」JSON；API Key 走原生认证时可留空。      |
| **System One 决策模型（可选）**         | `typesafe/jev-latest`<br>`aliyun/decision-model-preview`                                                             | JEV：`https://api.typesafe.ai/v1`<br>阿里云：`https://<工作区>.<地域>.maas.aliyuncs.com/compatible-mode/v1` | `https://api.typesafe.ai` 或实际阿里云工作区 Origin | 仅在平台管理端诊断与第 12 课自动路由第一级分类使用，不出现在 Chat 模型下拉框。  |

---

## 四、多模型自动路由与 Chat 可见性配置

### 4.1 配置「系统优化」自动路由（第 12 课起）

Agent 路由模块（`models/repository.py`）查找各角色 Provider 的规则如下：

1. 如果 `.env` 配置了 `COMPASS_ROUTING_<ROLE>_PROVIDER_ID`，精确按该 UUID 绑定（前提是该 Provider 处于启用状态）。
2. 如果留空未配 UUID，代码只按默认名称自动查找：`jev` 找已启用的决策模型，`flash` 找 `deepseek-flash` / `deepseek-v4-flash`，`pro` 找 `deepseek-v4-pro`。

因此，**只要你接入的模型不是上述精确默认名，或者你没有独立的 JEV 决策模型**，在 `/platform/models` 创建并测通 Provider 后，复制列表中的 Provider UUID，在根 `.env` 显式绑定并重启 Agent：

```dotenv
# 没有 JEV / 阿里云决策模型时，设为 flash_only（跳过第一级决策模型，直接用 Flash 分类）
COMPASS_ROUTING_MODE=flash_only

# 显式绑定你在 /platform/models 中创建的 Provider UUID（仅有一个模型时两项可填同一个 UUID）
COMPASS_ROUTING_FLASH_PROVIDER_ID=<轻量快速模型的 Provider UUID>
COMPASS_ROUTING_PRO_PROVIDER_ID=<主力分析模型的 Provider UUID>
```

### 4.2 Chat 模型下拉列表的三重准入检查

新建完 Provider 后，如果分析 Chat 里看不到该模型或发送报权限错误，依次核对这 3 项：

1. **Provider 类型与启用状态**：必须为生成模型（非 `decision`）且状态为「启用」。
2. **平台可见性**：在 `/platform/models` 中已对该模型开启租户开放可见性。
3. **成员调用权限**：平台管理员默认拥有全部权限；普通成员（如 `teaching.analyst`）必须在对应工作区同时具备 `module.analysis` 与显式授予的 `models.invoke` 权限。

---

## 五、第 23 课起知识库向量检索（Embedding）专项配置

第 23 课引入的 `search_documents` 支持「向量 + 词法混合检索（`hybrid`）」，其真实实现（`apps/agent/src/compass_agent/documents/embeddings.py`）有三条明确约束：

1. **固定向量规格**：请求 `POST <endpoint>/embeddings`，固定参数 `model: "text-embedding-3-small"`、`dimensions: 1024`（索引标识 `text-embedding-3-small:1024:v1`），且校验上游响应中的 `model` 字段仍为 `"text-embedding-3-small"`、返回长度为 1024 的有效浮点数组。
2. **Provider 选中规则**：Agent 查询数据库中所有 `enabled = true` 且 `vendor == "openai"` 的 Provider：
   - 若 `.env` 未配置 `COMPASS_EMBEDDING_PROVIDER_ID`，平台里**必须恰好只有 1 条**启用的 `openai` Provider 才会自动生效。
   - 若平台里启用了 **2 条及以上** `openai` Provider（例如同时配了 `openai/gpt-4.1` 和 `openai/gpt-4.1-mini`，或者用 `openai/` 前缀接了阿里云百炼与另一个中转站），**必须**在根 `.env` 中显式指定支持 `text-embedding-3-small` 的那一条：
     ```dotenv
     COMPASS_EMBEDDING_PROVIDER_ID=<支持 text-embedding-3-small 的 OpenAI Provider UUID>
     ```
3. **无 Embedding 时的平滑降级**：如果你当前只有不支持 `text-embedding-3-small` 的厂商接口，系统依然可正常运行；`search_documents` 会以 `retrievalMode: "lexical"` 执行词法检索，不会阻断其余课程练习。需要完整体验向量召回时，再配一条支持 `text-embedding-3-small` 的 OpenAI 官方或兼容端点并绑定到 `COMPASS_EMBEDDING_PROVIDER_ID`。

---

## 六、分阶段模型选型与 Token 成本控制策略

Compass 涉及多轮 ReAct 工具调用、子 Agent 并发与基准评测，合理分层选模可以把全程个人练习成本压到很低：

| 学习阶段                                               | 推荐选模思路                                                                                                     | 省钱实操技巧                                                                                                                           |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| **L11～L14（底座、路由、可靠性、观测）**               | 任意便宜的轻量模型即可跑通全部功能。                                                                             | 第 13 课「可靠性模拟测试」走内置模拟器，**零模型费用**；L14 观测联调发 3～5 条短问题即可验证完整 Trace。                               |
| **L15～L24（执行内核、沙箱、持久恢复、语义、检索）**   | 选 Tool Calling 稳定、价格适中的模型（如 `deepseek/deepseek-chat`、`openai/gpt-4.1-mini`、`openai/qwen-plus`）。 | 联调阶段在 Chat 面板把最大轮次（`maxSteps`）先收紧到 `6～8` 轮，避免因为 SQL 字段名不对或提示词偏差导致模型反复空转重试。              |
| **L25～L30（长任务、工具评测、Skill 归因与高管看板）** | **“双轨法”**：日常改代码、冒烟联调继续用轻量高性价比模型；做最终效果验收、复杂归因和看板生成时切到主力强模型。   | 跑 L27（20 题基准）或 L29（12 题三轮评测）脚本前，先抽 **2～3 道代表题** 跑通全流程与指标输出，确认无环境/配置错误后再决定是否跑全量。 |

### 第 31～36 课的联调选择

| 课次             | 什么时候需要模型                                        | 如何减少重复调用                 |
| ---------------- | ------------------------------------------------------- | -------------------------------- |
| 31 · MCP Gateway | 先验证连接和授权，真实对话调用工具时沿用主模型          | 先单独检查工具是否可见           |
| 32 · 记忆服务    | 独立库、用户隔离和就绪检查可以先做                      | 先验证保存和读取，再接入对话     |
| 33 · 异步抽取    | 需要抽取记忆时检查抽取模型和个人开关                    | 先跑一段短会话，核对后台任务     |
| 34 · 记忆检索    | 做向量检索时核对记忆服务的模型绑定和维度                | 先验证一条样本的写入与召回       |
| 35 · MemoryOps   | 按[课程复验说明](memoryops.md)核对模型和可选的 JEV 配置 | 优先复算已有记录，再决定是否重跑 |
| 36 · EvalOps     | 浏览候选样本和特征字典无需另接模型                      | 需要生成新样本时再运行对应对话   |

### 4 条通用防失控习惯

1. **善用 L16 预算保护**：做长任务实验时，可开启 `COMPASS_CONTROLLED_AUTONOMY_ENABLED` 或在 Chat 发送前设置 `maxSteps` 和 `timeoutSeconds` 上限。
2. **用 L14 Langfuse / L26 ContextOps 看账单**：每一轮都能看到分类、规划、主生成和子任务的输入/输出 Token 占比；如果某轮单次输入骤增，先检查大工具结果是否外置落盘或上下文是否触发压缩。
3. **模型能力核对优先看 Tool Calling**：第 15 课之后若遇到模型只输出纯文本 SQL 而不真正调用 `database_query`，首先在 `/platform/models` 检查该模型是否原生支持 Function Calling（部分纯推理变体或旧型号在特定网关下不支持 tools 参数）。
4. **守住密钥安全红线**：API Key 只在 Web 后台加密录入，不写进 `.env`、代码、Prompt 或 Git 提交；只妥善备份本机的 `COMPASS_MODEL_ENCRYPTION_KEY`。

---

## 七、模型接入常见报错速查表

| 报错码 / 现象                                      | 常见原因                                                                                                                          | 排查与解决步骤                                                                                                                           |
| -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| 模型管理页提示不可用 / 503                         | `.env` 中 `COMPASS_AGENT_SERVICE_TOKEN` 或 `COMPASS_MODEL_ENCRYPTION_KEY` 留空                                                    | 按 [上篇指南 3.2](../pre-lesson-14-setup.md#32-必须手动生成的两项安全密钥关键) 生成并写入 `.env`，重启服务。                             |
| `endpoint_not_allowed`                             | 自定义 Base URL 使用了 `http://`、内网/本地地址、Origin 未加入 `COMPASS_MODEL_ALLOWED_ORIGINS`，或决策模型末尾误填了 `/systemone` | 核对 Base URL 须为公网 HTTPS；把精确 `https://<域名>` 加入 `.env` 并重启 Agent；决策模型去掉结尾 `/systemone`。                          |
| `validation_failed`（填写连接参数时）              | `connection_params` 传入了非法 JSON、超过 32 KiB，或包含了 `api_key`/`base_url`/`timeout` 等保留字段                              | 仅在 `connection_params` 中填写 SDK 连接字段（如 `api_version`、`extra_headers`），保留字段通过界面专用输入框填写。                      |
| 自动路由报找不到 Flash / Pro 模型                  | 模型标识不是默认 `deepseek-flash` / `deepseek-v4-pro`，或缺少决策模型但仍为 `jev_with_flash`                                      | 在 `.env` 设 `COMPASS_ROUTING_MODE=flash_only`，并填入 `COMPASS_ROUTING_FLASH_PROVIDER_ID` 与 `COMPASS_ROUTING_PRO_PROVIDER_ID` 后重启。 |
| 普通成员在 Chat 发消息报 403 / 无法选模型          | 未开启模型平台可见性，或工作区未给该成员授予 `models.invoke`                                                                      | 平台管理员确认开启可见性；租户/工作区管理员在成员权限中勾选 `models.invoke`。                                                            |
| `select_one_enabled_openai_provider`               | 平台启用了 0 条或 ≥2 条 `vendor=openai` Provider，且未设置 `COMPASS_EMBEDDING_PROVIDER_ID`                                        | 在 `.env` 明确指定支持 `text-embedding-3-small` 的 OpenAI Provider UUID 到 `COMPASS_EMBEDDING_PROVIDER_ID` 后重启。                      |
| `openai_model_mismatch` / `invalid_openai_vectors` | 兼容网关在 `/embeddings` 接口改写了返回 `model` 名，或忽略了 `dimensions: 1024` 返回了其他维度向量                                | 改用严格兼容 OpenAI `text-embedding-3-small`（1024 维）的端点，或先接受自动降级为 `lexical` 检索。                                       |
| 已有 Provider 解密失败                             | 更换了 `.env` 中的 `COMPASS_MODEL_ENCRYPTION_KEY`                                                                                 | 恢复原备份密钥；若已丢失旧密钥，在 `/platform/models` 重新编辑保存各 Provider 的 API Key 覆盖旧密文。                                    |
