<span id="scope"></span>



## 范围与示例约定

资料整理日期：2026-10-26。响应数值为教学构造，未执行鉴权调用。

本文只比较 **TypeSafe 原厂 Jev、OpenAI Decisions、Microsoft Foundry 的 Microsoft-Decision-1、Perplexity Decisions**。不把 OpenRouter、第三方代理、Azure OpenAI 的 Luna 接口或名称相近的网站混入原厂协议。

**端点、容器与合批差异**

① Jev 原厂端点是 `https://api.typesafe.ai/v1/systemone`，`model` 是必填；其他站点的 `/v1/decisions`、20 题 / 100 KB 等限制不适用于该原厂接口。② Perplexity 虽使用 `/v1/decisions`，请求却是 `state + questions map`，不是 OpenAI 的 `input + questions array`。③ 多题并非一概“互不影响”：Perplexity 主模型明确存在分组效应。[\[J1\]](#source-J1 "TypeSafe · System One API")[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

| 证据层级 | 文档中如何使用 | 不能据此声称什么 |
| --- | --- | --- |
| 依据 OpenAPI | TypeSafe / Perplexity 官方 OpenAPI；OpenAI 完整 API Reference。 | 不代表本次进行了鉴权调用，也不代表已穷尽服务端未公开验证规则。 |
| 依据官方文档 | Microsoft Learn、模型卡与官方示例中明确写出的行为。 | 不能照抄 Jev 的 255 选项、10 等级、nullable、图片或实验参数到微软。 |
| 工程归纳 | 本文的 TypeScript 读模型、设计理念与适配建议；均有标注。 | 不是厂商发布的 SDK，不冒充规范性声明。 |
| 结构演示 | 本文同题响应 JSON 的概率、置信度和 token 数为人工构造。 | 不是四家实测结果，不能用来比较准确率、延迟或成本。 |

**示例如何使用**

cURL 和 Python 示例指向官方端点，需使用自己的密钥、模型权限及部署配置。响应中的概率与 token 数为人工构造；原资料与本次站点整合均未执行鉴权调用。Microsoft 未取得完整公开 Schema 的约束继续标为“未确认”。

类型记法：`?` 表示可省略；`| null` 表示可以显式传 JSON null，两者不同。厂商独立章节完整列出各自顶层字段、问题分支和返回分支；共同 JSON 类型只在下方定义一次。Microsoft 的 `?` 仅代表本文客户端容错选择，另有明确说明。

本文共用的基础类型

```typescript
type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type JsonObject = { [key: string]: Json };
// 下列 Content 不允许顶层 number / boolean / null；内部 JSON 值不限。
type Content = string | JsonObject | Json[];
```

<span id="overview"></span>



## 四家接口对照

比较入口、题型与返回容器，再查阅厂商字段。

| 维度 | Jev / TypeSafe | OpenAI | Microsoft Foundry | Perplexity |
| --- | --- | --- | --- | --- |
| POST 端点 | `api.typesafe.ai/v1/systemone` | `api.openai.com/v1/decisions` | `{resource}/providers/microsoft/v1/systemone` | `api.perplexity.ai/v1/decisions` |
| 认证 | Bearer API Key | Bearer API Key | `api-key` 或 Entra Bearer | Bearer API Key |
| model 的请求语义 | 模型名 / 别名，如 `jev-1.14.0` | 当前 Reference：`gpt-6-luna` | 自己的 **deployment name** | 主模型 / Flash 模型名或别名 |
| 全部顶层入参 | model / state / questions / assets? | model / input / questions / prompt\_cache\_key? / prompt\_cache\_options? / safety\_identifier? | 公开调用：model / state / questions | 仅 model / state / questions；未知顶层字段 400 |
| 问题及结果容器 | `Record<name,…>` | 数组；按提交顺序返回；name 可省略 | `Record<name,…>` | `Record<name,…>` |
| 决策原语 | noul / choice / score / box（实验） | predicate / choice / score；答案另含 refusal | noul / choice / score | noul / choice / score |
| 每请求题量 | ≥1；无独立题数上限声明，受上下文限制 | 1–400 | 未找到公开硬上限 | 1–128；题名非空 |
| Choice 选项 | 1–255；键为字符串 | 2–255；value 是 string 或 boolean | 官方示例采用字符串键；硬上限未确认 | 1–255；键为字符串 |
| Score 等级 | 1–10；零起点数组位置 | 2–10；label + description，零起点位置 | 有序量表；硬上限未确认 | 1–10；建议至少 2 |
| 多模态 | assets 引用；需实验 Header；PNG/JPEG | input / instructions 中的 image part；URL 或 data URL | 当前模型仅文本 | state 任意层级 image\_url part；仅 data URL |
| 响应模型标识 | 可将别名解析为实际模型名 | 返回实际使用模型 | 返回底层模型名，可能不同于 deployment | **原样回显请求名**；别名不是版本凭证 |
| 契约证据完整性 | 官方 OpenAPI | 完整 Reference | 指南 + 模型卡；未找到完整机器可读 Schema | 官方 OpenAPI |

上表依据各家直接服务，不代表第三方网关的兼容层。[\[J1\]](#source-J1 "TypeSafe · System One API")[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[J8\]](#source-J8 "TypeSafe · Models")[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[O2\]](#source-O2 "OpenAI · Decisions guide")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[M2\]](#source-M2 "Microsoft Foundry · 模型卡")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 业务状态 → 命名判断

核心是紧凑的决策函数；同一组原语再扩展媒体资产和定位能力。

### Agent 证据 → 强类型查询

输入兼容会话和工具轨迹，同时暴露缓存、用户安全标识、逐题拒答。

### 部署资源 → 受治理调用

System One 风格置于 Foundry 部署、身份与配额体系内；模型名与部署名解耦。

### 紧凑协议 → 批量评分

与 Jev 相似的核心形状，但模型分组、图片编码和置信度有独立语义。

**迁移时分别核对结构与语义**

四家都把证据与有限答案空间分开；但“JSON 可转换”“业务语义等价”“概率可比较”“执行成本相同”是四个不同问题。后文逐一展开。

<span id="scenario"></span>



## 同一张工单，三项判断

同一张重复扣款工单，完成三项独立业务判断。

案例是**工单分类**，不是自动退款授权。三个任务分别为：是否属于账单问题、归属哪个团队、处理优先级处于哪一档。所有厂商接收相同事实和同义标准，保留各自原生协议。

共同业务状态 state

```json
{
  "ticket_id": "T-20261026-001",
  "message": "同一笔订单被扣了两次款。我已经联系三次了，今天还没解决。",
  "order": {
    "id": "O-10086",
    "currency": "CNY",
    "amount": 299,
    "payment_records": [
      {
        "transaction_id": "TX-1",
        "status": "captured",
        "amount": 299
      },
      {
        "transaction_id": "TX-2",
        "status": "captured",
        "amount": 299
      }
    ]
  },
  "customer_contact_count": 3
}
```

| 逻辑问题 | Jev / Microsoft / Perplexity | OpenAI | 业务解释 |
| --- | --- | --- | --- |
| billing\_related | type=noul；可分别定义 true / false | type=predicate；将正反标准写入 instructions | 输出“是”的概率；不是直接 bool。 |
| team | type=choice；criteria 是命名 map | type=choice；choices 是 value / description 数组 | 只选一个团队；多标签场景可拆为多个二元问题。 |
| urgency | type=score；criteria 是有序标准数组 | type=score；levels 是有序 label / description 数组 | 标准位置为 0、1、2；返回期望值可能是 1.10，不是只能返回整数。 |

问题表达方式按官方原语映射；映射本身是本文示例设计。[\[J3\]](#source-J3 "TypeSafe · Choice")[\[J4\]](#source-J4 "TypeSafe · Score")[\[J5\]](#source-J5 "TypeSafe · Noul")[\[O2\]](#source-O2 "OpenAI · Decisions guide")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")

**对比实验的固定条件**

题目文本、选项顺序、候选集、等级数量、同批问题组合、模型版本和缓存冷热都应记录。尤其 Perplexity 主模型会看到同组其他问题，不能把“单题跑 Jev、多题跑 Perplexity”当成严格同条件评测。[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")

<span id="jev"></span>



## Jev：请求与响应

本节使用 TypeSafe 原厂接口。

依据官方 OpenAPI 原厂 `POST https://api.typesafe.ai/v1/systemone`。鉴权为 `Authorization: Bearer $TYPESAFE_API_KEY`。以下列出全部公开顶层字段与四种 Question / Answer 分支。[\[J1\]](#source-J1 "TypeSafe · System One API")[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")

### 4.1 请求字段

Jev 请求：4 个顶层字段 + 4 种问题 + 图片资产

```typescript
type JevRequest = {
  model: string;
  state: Content;
  questions: Record<string, JevQuestion>;
  assets?: Record<string, ImageAsset>;
};

type JevQuestion =
  | { type: "noul";
      instructions?: Content | null;
      criteria?: { true?: Content | null; false?: Content | null } | null }
  | { type: "choice";
      instructions?: Content | null;
      criteria: Record<string, Content | null> }
  | { type: "score";
      instructions?: Content | null;
      criteria: Content[] }
  | { type: "box";
      instructions?: Content | null };

// OpenAPI 未把以下资产属性列入 required；但传图片必须满足媒介的语义条件。
type ImageAsset = {
  type?: "image";
  format?: "png" | "jpg" | "jpeg";
  data_base64?: string; // 纯 base64，而不是 data: URL
  part?: string;        // multipart 中的二进制 part 名；优先于 data_base64
};
```

| 字段路径 | 必填 / 空值 | 类型与边界 | 用途 / 易错点 |
| --- | --- | --- | --- |
| model | 必填 | string；模型名或别名 | 例 `jev-1.14.0` / `jev-latest`；`GET /v1/models` 查询可用模型。 |
| state | 必填；顶层不可 null | Content | 可以直接传业务 JSON；不要先无谓 stringify。 |
| questions | 必填 | map，至少 1 个问题 | key 是应用选择的题名，响应原样映射；不是候选答案。 |
| questions.\*.type | 必填 | noul / choice / score / box | 不同分支不同返回结构。 |
| \*.instructions | 可省略，也可 null | Content | null | Schema 上可选并不意味着没有任务定义也有业务意义；示例始终提供。 |
| noul.criteria | 可省略，也可 null | 仅 true / false 的定义对象 | 两个子字段可省略或 null；不是 JSON 布尔结果。 |
| choice.criteria | 必填 | 1–255 个字符串键；值为 Content 或 null | 键是最终结果标签；null 可只依赖标签自身表达。 |
| score.criteria | 必填 | 1–10 个 Content；元素不可 null | 数组下标就是数值等级，不提供任意数字权重。 |
| assets | 可省略；存在时非空 | 占位符 → ImageAsset 的 map | 占位符在 state / instructions / criteria 的字符串中展开。 |
| assets.\*.data\_base64 | JSON 媒体路径使用 | string，纯 base64 | 不是 `data:image/png;base64,…`；同时给出 format。 |
| assets.\*.part | multipart 媒体路径使用 | string，引用二进制 part 名 | 若与 data\_base64 同时出现，part 优先；不要依赖冲突输入。 |
| assets.\*.format | base64 路径使用 | png / jpg / jpeg | 实际内容应与声明格式相符。 |
| assets.\*.type | OpenAPI 未列为 required | 若提供为 image | 实用请求应显式填写，不把 Schema 的宽松约束当成推荐写法。 |

字段 required / nullable 来自 OpenAPI；媒介组合语义来自 Images 指南。[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[J6\]](#source-J6 "TypeSafe · Images")

### 4.2 Headers、载荷与上下文限制

| 项目 | 公开约束 | 接入含义 |
| --- | --- | --- |
| 普通 JSON | Content-Type: application/json；UTF-8，无 BOM | 优先用 JSON 序列化器，不手拼字符串。 |
| 图片 / box 开关 | `TypeSafe-Danger-Zone-Images: true` | 图片当前属实验路径；box 需要支持它的 Jev 版本。 |
| 长上下文开关 | `TypeSafe-Danger-Zone-Long-Context: true` | 默认每请求 64K，state + 任一题 32K；实验模式两项均可到 262K。 |
| 体积 / 嵌套 | 请求体 32 MiB；内容 JSON 最多 64 层 | 长上下文不等于允许无限 HTTP 体积。 |
| 压缩 | gzip / x-gzip / zstd；仅单层；zstd window ≤8 MiB | 压缩前后均有 32 MiB 限制。 |
| 图片 | PNG / JPEG；边长 280–1568；面积 78,400–2,458,624 像素 | 不自动替调用方调整违规尺寸；动画 PNG 不接受。 |
| 图片体积 | 单图解码后 ≤16 MiB；不同图片合计 ≤32 MiB；展开请求仍有限制 | 重复占位引用会重复计入展开大小；不是免费复用。 |

这些是 TypeSafe 自己的约束，不是 System One 所有实现的通用常数。[\[J1\]](#source-J1 "TypeSafe · System One API")[\[J6\]](#source-J6 "TypeSafe · Images")[\[J7\]](#source-J7 "TypeSafe · Box")[\[J8\]](#source-J8 "TypeSafe · Models")

### 4.3 响应字段

Jev 响应：顶层 3 字段；各分支字段均有明确契约

```typescript
type JevResponse = {
  model: string;
  answers: Record<string, JevAnswer>;
  usage: { input_tokens: number; output_tokens: number };
};
type JevAnswer =
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string; confidence: number;
      probabilities: Record<string, number> }
  | { type: "score"; score: number; confidence: number;
      legend: Record<string, Content>; probabilities: Record<string, number> }
  | { type: "box";
      box: { top: number; bottom: number; left: number; right: number };
      confidence: number | null };
// number 表示 JSON 数值；usage 的两个计数在官方 Schema 中为 integer。
```

| 字段 | 语义 | 不要误读 |
| --- | --- | --- |
| answers.\*.noul | P(yes / true)，0–1 | noul=0.1 是强烈偏向“否”，不是“只有 10% 置信”。 |
| choice / probabilities | 概率最大的键；完整候选概率分布 | choice 的 confidence 不是简单等于选中概率。 |
| score / legend | Σ i·pᵢ；legend 将字符串索引映射回标准 | score 范围 0 至 n−1，不是统一 0–1。 |
| box | 图像左上角原点的归一化 top/bottom/left/right | 不是像素坐标；confidence 明确允许 null。 |
| model | 回答问题的模型名 | 可以不同于请求传入的别名。 |
| usage | input\_tokens / output\_tokens | 不生成自然语言 ≠ output\_tokens 必然为 0。 |

字段形状与边界据官方 OpenAPI、原语及置信度文档。[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[J4\]](#source-J4 "TypeSafe · Score")[\[J5\]](#source-J5 "TypeSafe · Noul")[\[J7\]](#source-J7 "TypeSafe · Box")[\[J9\]](#source-J9 "TypeSafe · Confidence")

### 4.4 cURL 请求与示例响应

Jev · 保存请求并真实调用官方端点

```bash
set -eu
: "${TYPESAFE_API_KEY:?请先在环境变量中设置 API Key}"
cat > jev.request.json <<'JSON'
{
  "model": "jev-1.14.0",
  "state": {
    "ticket_id": "T-20261026-001",
    "message": "同一笔订单被扣了两次款。我已经联系三次了，今天还没解决。",
    "order": {
      "id": "O-10086",
      "currency": "CNY",
      "amount": 299,
      "payment_records": [
        {
          "transaction_id": "TX-1",
          "status": "captured",
          "amount": 299
        },
        {
          "transaction_id": "TX-2",
          "status": "captured",
          "amount": 299
        }
      ]
    },
    "customer_contact_count": 3
  },
  "questions": {
    "billing_related": {
      "type": "noul",
      "instructions": "这张工单是否涉及支付、扣款、账单或退款问题？",
      "criteria": {
        "true": "涉及支付、扣款、账单或退款。",
        "false": "仅涉及产品功能、使用方法或账号登录，不涉及资金。"
      }
    },
    "team": {
      "type": "choice",
      "instructions": "根据主要问题，选择最应该负责处理的团队。",
      "criteria": {
        "billing": "支付、重复扣款、账单和退款问题。",
        "technical": "软件缺陷、系统报错和服务中断。",
        "support": "产品使用方法、一般咨询和账号协助。"
      }
    },
    "urgency": {
      "type": "score",
      "instructions": "按照以下有序标准评估处理优先级。",
      "criteria": [
        "一般咨询，可按正常队列处理。",
        "重复联系或已造成经济影响，需要优先处理。",
        "服务全面中断或存在明确安全风险，需要立即处理。"
      ]
    }
  }
}
JSON

curl --silent --show-error --fail-with-body --connect-timeout 10 --max-time 90 \
  --request POST "https://api.typesafe.ai/v1/systemone" \
  --header "Authorization: Bearer $TYPESAFE_API_KEY" \
  --header 'Content-Type: application/json' \
  --data-binary @jev.request.json \
  --dump-header jev.response.headers \
  --output jev.response.body

cat jev.response.body
```

**以下响应仅用于结构阅读**

概率和 token 数为本文人工示例，不是 API 实测；四家示例故意采用相同分布，以便直观看到协议差异。

Jev · illustrative response

```json
{
  "model": "jev-1.14.0",
  "answers": {
    "billing_related": {
      "type": "noul",
      "noul": 0.98
    },
    "team": {
      "type": "choice",
      "choice": "billing",
      "confidence": 0.91,
      "probabilities": {
        "billing": 0.94,
        "technical": 0.02,
        "support": 0.04
      }
    },
    "urgency": {
      "type": "score",
      "score": 1.1,
      "confidence": 0.7,
      "legend": {
        "0": "一般咨询，可按正常队列处理。",
        "1": "重复联系或已造成经济影响，需要优先处理。",
        "2": "服务全面中断或存在明确安全风险，需要立即处理。"
      },
      "probabilities": {
        "0": 0.05,
        "1": 0.8,
        "2": 0.15
      }
    }
  },
  "usage": {
    "input_tokens": 320,
    "output_tokens": 3
  }
}
```

### 4.5 接入特点

**工程解读：**state 和问题契约分离，有利于业务系统直接传领域状态；questions map 让应用按稳定业务键读取答案。统一的 Content 类型容许结构化标准，assets 通过占位引用把图片放进同一决策空间。代价是调用方需自己维护版本、字段定义和实验功能开关。

<span id="openai"></span>



## OpenAI：消息、问题与答案

顶层 6 字段；8 种输入项；3 种问题；4 种结果。

依据 API Reference `POST https://api.openai.com/v1/decisions`，Bearer Key。顶层公开参数共 6 个。当前 Reference 的 model 限定为 `gpt-6-luna`。[\[O1\]](#source-O1 "OpenAI · Create a decision")

### 5.1 请求字段与 input 类型

OpenAI 请求：顶层、8 种输入 item、所有嵌套 part 和问题分支

```typescript
type OpenAIRequest = {
  model: "gpt-6-luna";
  input: string | InputItem[];
  questions: OpenAIQuestion[];
  prompt_cache_key?: string | null;
  prompt_cache_options?: {
    mode?: "implicit" | "explicit" | null;
    ttl?: "30m";
  } | null;
  safety_identifier?: string | null;
};
type Breakpoint = { mode: "explicit" };
type ImageDetail = "low" | "high" | "auto" | "original";
type InputText = {
  type: "input_text"; text: string;
  prompt_cache_breakpoint?: Breakpoint | null;
};
type InputImage = {
  type: "input_image"; image_url: string;
  detail?: ImageDetail | null;
  prompt_cache_breakpoint?: Breakpoint | null;
};
type InputJSON = { type: "input_json"; data: JsonObject | JsonObject[] };
type InputPart = InputText | InputImage | InputJSON;

type CallStatus = "in_progress" | "completed" | "incomplete";
type CallMetadata = { id?: string | null; status?: CallStatus | null };
type InputItem =
  | { role: "user"; content: string | InputPart[]; type?: "message" }
  | { role: "developer"; content: string | InputText[]; type?: "message" }
  | { role: "system"; content: string | InputText[]; type?: "message" }
  | { role: "assistant"; type?: "message";
      content: string | (
        { type: "output_text"; text: string } |
        { type: "refusal"; refusal: string }
      )[];
      phase?: "commentary" | "final_answer" | null }
  | (CallMetadata & {
      type: "function_call"; call_id: string; name: string;
      arguments: string; namespace?: string | null })
  | (CallMetadata & {
      type: "function_call_output"; call_id: string;
      output: string | (InputText | InputImage)[] })
  | (CallMetadata & {
      type: "custom_tool_call"; call_id: string; name: string;
      input: string; namespace?: string | null })
  | (CallMetadata & {
      type: "custom_tool_call_output"; call_id: string;
      output: string | (InputText | InputImage)[] });

// 问题指令的 parts 不能照搬输入 parts 的缓存断点字段。
type QuestionPart =
  | { type: "input_text"; text: string }
  | { type: "input_image"; image_url: string; detail?: ImageDetail | null }
  | InputJSON;
type Instructions = string | QuestionPart[];
type OpenAIQuestion =
  | { type: "predicate"; name?: string; instructions: Instructions }
  | { type: "choice"; name?: string; instructions: Instructions;
      choices: { value: string | boolean; description?: string }[] }
  | { type: "score"; name?: string; instructions: Instructions;
      levels: { label: string; description?: string }[] };
```

| 字段路径 | 必填 / 空值 | 完整语义 |
| --- | --- | --- |
| model | 必填 string | 当前仅 gpt-6-luna；不要使用本文之外的网关模型别名。 |
| input | 必填 | 字符串或 InputItem\[\]。业务对象需放进 `{type:"input_json",data:…}`，再放入 user.content；不能直接传顶层对象。 |
| questions | 必填，1–400 | predicate / choice / score 的数组；返回答案顺序与请求一致。 |
| questions\[\].name | 可省略 string；非 nullable | 省略后响应 name=null。建议自己设唯一稳定名，但不要把建议当成接口强制。 |
| questions\[\].instructions | 三个分支都必填 | string 或 QuestionPart\[\]；可含文本、图片、JSON。 |
| choice.choices | 必填，2–255 | value 为 string 或 boolean，值须唯一；`true` 与 `"true"` 是两个不同候选。 |
| choice.choices\[\].description | 可省略 string | 与 value 分离的说明，不是任意 JSON。 |
| score.levels | 必填，2–10 | 每级必需 label；description 可省略；下标确定分值。 |
| prompt\_cache\_key | 可省略或 null；≤64 字符 | 用于缓存复用分区，不是鉴权凭证。 |
| prompt\_cache\_options | 可省略或 null | mode 可为 implicit / explicit / null；ttl 可省略或 30m。 |
| safety\_identifier | 可省略或 null；≤128 字符 | 组织作用域内调用方提供的终端用户不透明标识，不等于认证用户身份。 |

字段类型以 Reference 为准；等级数量以官方 guide 补充。[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[O2\]](#source-O2 "OpenAI · Decisions guide")

### 5.2 八种输入项的 content 类型

| item | 必需字段 | 可选字段 | 内容限制 |
| --- | --- | --- | --- |
| user message | role=user, content | type=message | string 或 text / image / JSON parts。 |
| developer message | role=developer, content | type=message | string 或 text parts；不是任意多模态消息。 |
| system message | role=system, content | type=message | string 或 text parts。 |
| assistant message | role=assistant, content | type；phase=commentary/final\_answer/null | string 或 output\_text / refusal parts；这里 refusal 包含文本。 |
| function\_call | type, call\_id, name, arguments | id, namespace, status（均可 null） | arguments 是字符串化 JSON，而不是对象。 |
| function\_call\_output | type, call\_id, output | id, status（可 null） | output 是 string 或 text / image parts；未列 input\_json part。 |
| custom\_tool\_call | type, call\_id, name, input | id, namespace, status（可 null） | input 是字符串，区别于 function\_call 的 arguments。 |
| custom\_tool\_call\_output | type, call\_id, output | id, status（可 null） | output 是 string 或 text / image parts。 |

**工具轨迹用于评分输入**

每个工具 output 要与已有 call\_id 对应。这个端点的请求没有工具注册表，也不返回待执行工具调用。将已有 Agent 轨迹交给它评分，不等于启动另一个自主 Agent。[\[O1\]](#source-O1 "OpenAI · Create a decision")

### 5.3 嵌套类型与长度约束

| 对象 / 字段 | 边界 | 落地提醒 |
| --- | --- | --- |
| input\_text.text / output\_text.text / assistant refusal 文本 | 0–10,485,760 字符 | 字段允许长度不等于模型实际上下文窗口。 |
| input\_image.image\_url | 公开 HTTP(S) URL 或 data URL；Schema 长度 ≤1,073,741,824 字符 | 不是承诺允许 1 GiB 图片上传；不支持 file\_id。 |
| input\_image.detail | low / high / auto / original / null；默认 auto | 使用该模型的图像 profile。 |
| input\_json.data | 对象或对象数组；内部可任意 JSON 值；32 层容器、10,000 个值、紧凑 UTF-8 ≤256 KiB | 不是任意原子值，也不是任意 mixed 顶层数组。 |
| call\_id | 1–64 字符 | 调用与结果使用相同标识。 |
| function\_call.name / custom\_tool\_call.name | 分别 1–128 / 1–64 字符 | 不能因为名字相近就共用相同验证上限。 |
| namespace | 若非 null，1–64 字符 | 两个 call 类型可用；output 无 namespace 字段。 |
| arguments / custom\_tool\_call.input / id | 各最大 1,048,576 字符；id 可省略 / null | arguments 是 JSON string，须正确二次序列化。 |
| question name / label / description | 各最大 1,048,576 字符；下限 0 | 生产侧应施加更小的自定义限制，避免把极端 Schema 上界当正常用法。 |
| prompt\_cache\_breakpoint | 仅输入 text / image part；{mode:"explicit"}，可省略 / null | input\_json 和 question instructions parts 未声明这个字段。 |

以上是字面 Schema 限制，不能替代 endpoint payload、token 或账户限额。[\[O1\]](#source-O1 "OpenAI · Create a decision")

### 5.4 缓存契约

默认 mode=implicit：自动一个隐式断点，并可写入最近三个显式断点。mode=explicit 不建隐式断点，最多写最近四个显式断点；若没有显式断点，则不使用 prompt caching。每请求最多四个写入断点，ttl 当前只有 30m；匹配考虑会话最近 80 个断点。响应 usage 单独报告缓存读取与写入 token。[\[O1\]](#source-O1 "OpenAI · Create a decision")

### 5.5 响应字段与 refusal 分支

OpenAI 响应：4 种答案 + 完整 usage

```typescript
type OpenAIResponse = {
  model: string;
  answers: OpenAIAnswer[];
  usage: {
    input_tokens: number;
    input_tokens_details: { cache_write_tokens: number; cached_tokens: number };
    output_tokens: number;
    output_tokens_details: { reasoning_tokens: number };
    total_tokens: number;
  };
};
type OpenAIAnswer =
  | { type: "predicate"; name: string | null; probability: number }
  | { type: "choice"; name: string | null; choice: string | boolean;
      confidence: number;
      probabilities: { value: string | boolean; probability: number }[] }
  | { type: "score"; name: string | null; score: number; confidence: number;
      probabilities: { value: number; label: string; probability: number }[] }
  | { type: "refusal"; name: string | null };
// score 概率项的 value 是整数等级索引；所有 token 计数均为整数。
// 返回的 refusal 没有声明 reason / refusal 文本字段。
```

**输入与输出的 refusal 字段**

输入 assistant 消息的 refusal part 含 `refusal: string`；**Decisions 返回的 refusal answer 只有 type 和 name**。逐题拒答不代表整个 HTTP 请求失败，同批其他题仍可有结果。[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[O2\]](#source-O2 "OpenAI · Decisions guide")

### 5.6 cURL 请求与示例响应

OpenAI · 使用原生 input\_json 传递同一业务状态

```bash
set -eu
: "${OPENAI_API_KEY:?请先在环境变量中设置 API Key}"
cat > openai.request.json <<'JSON'
{
  "model": "gpt-6-luna",
  "input": [
    {
      "role": "user",
      "content": [
        {
          "type": "input_json",
          "data": {
            "ticket_id": "T-20261026-001",
            "message": "同一笔订单被扣了两次款。我已经联系三次了，今天还没解决。",
            "order": {
              "id": "O-10086",
              "currency": "CNY",
              "amount": 299,
              "payment_records": [
                {
                  "transaction_id": "TX-1",
                  "status": "captured",
                  "amount": 299
                },
                {
                  "transaction_id": "TX-2",
                  "status": "captured",
                  "amount": 299
                }
              ]
            },
            "customer_contact_count": 3
          }
        }
      ]
    }
  ],
  "questions": [
    {
      "type": "predicate",
      "name": "billing_related",
      "instructions": "这张工单是否涉及支付、扣款、账单或退款问题？ 是：涉及支付、扣款、账单或退款。 否：仅涉及产品功能、使用方法或账号登录，不涉及资金。"
    },
    {
      "type": "choice",
      "name": "team",
      "instructions": "根据主要问题，选择最应该负责处理的团队。",
      "choices": [
        {
          "value": "billing",
          "description": "支付、重复扣款、账单和退款问题。"
        },
        {
          "value": "technical",
          "description": "软件缺陷、系统报错和服务中断。"
        },
        {
          "value": "support",
          "description": "产品使用方法、一般咨询和账号协助。"
        }
      ]
    },
    {
      "type": "score",
      "name": "urgency",
      "instructions": "按照以下有序标准评估处理优先级。",
      "levels": [
        {
          "label": "L0",
          "description": "一般咨询，可按正常队列处理。"
        },
        {
          "label": "L1",
          "description": "重复联系或已造成经济影响，需要优先处理。"
        },
        {
          "label": "L2",
          "description": "服务全面中断或存在明确安全风险，需要立即处理。"
        }
      ]
    }
  ]
}
JSON

curl --silent --show-error --fail-with-body --connect-timeout 10 --max-time 90 \
  --request POST "https://api.openai.com/v1/decisions" \
  --header "Authorization: Bearer $OPENAI_API_KEY" \
  --header 'Content-Type: application/json' \
  --data-binary @openai.request.json \
  --dump-header openai.response.headers \
  --output openai.response.body

cat openai.response.body
```

**响应为人工结构示例**

confidence 数值只是展示字段位置，不代表 OpenAI 使用 Jev 或 Perplexity 的置信度公式；缓存 / reasoning / output token 的示例 0 也不是接口恒定值。

OpenAI · illustrative response

```json
{
  "model": "gpt-6-luna",
  "answers": [
    {
      "type": "predicate",
      "name": "billing_related",
      "probability": 0.98
    },
    {
      "type": "choice",
      "name": "team",
      "choice": "billing",
      "confidence": 0.91,
      "probabilities": [
        {
          "value": "billing",
          "probability": 0.94
        },
        {
          "value": "technical",
          "probability": 0.02
        },
        {
          "value": "support",
          "probability": 0.04
        }
      ]
    },
    {
      "type": "score",
      "name": "urgency",
      "score": 1.1,
      "confidence": 0.7,
      "probabilities": [
        {
          "value": 0,
          "label": "L0",
          "probability": 0.05
        },
        {
          "value": 1,
          "label": "L1",
          "probability": 0.8
        },
        {
          "value": 2,
          "label": "L2",
          "probability": 0.15
        }
      ]
    }
  ],
  "usage": {
    "input_tokens": 320,
    "input_tokens_details": {
      "cache_write_tokens": 0,
      "cached_tokens": 0
    },
    "output_tokens": 0,
    "output_tokens_details": {
      "reasoning_tokens": 0
    },
    "total_tokens": 320
  }
}
```

### 5.7 接入特点

**工程解读：**其设计更贴近 Agent 的消息与工具证据模型。数组保留顺序，带类型 value 避免布尔值被 JSON key 字符串化；显式 refusal 和 usage 细分方便把评分接入既有平台治理。代价是协议适配面更大，role 与 content 的合法组合必须准确验证。

<span id="microsoft"></span>



## Microsoft：部署与接口

未取得完整验证 Schema 的字段，在表中标注未知。

依据 Microsoft Learn 本节专指 **Microsoft-Decision-1**，不是 Azure 上托管的 OpenAI Luna。端点为 `{FOUNDRY_RESOURCE_ENDPOINT}/providers/microsoft/v1/systemone`。[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[M2\]](#source-M2 "Microsoft Foundry · 模型卡")

**Microsoft 公开规格的范围**

Microsoft Learn 提供调用示例、结果语义和错误状态。原资料未取得该端点独立的完整 OpenAPI / JSON Schema；以下请求子集、兼容读取类型与响应形状示例各自标明依据。

### 6.1 资源地址、部署名与认证

| 项目 | 正确规格 | 常见错误 |
| --- | --- | --- |
| 资源地址 | 使用部署详情页的 Foundry 资源根端点 | 不是 `/api/projects/…` 项目端点，不是 Azure OpenAI chat URL。 |
| 路径 | `/providers/microsoft/v1/systemone` | 官方示例没有额外 api-version；不凭经验添加。 |
| 请求 model | 已部署的 deployment name，例如 team-routing-prod | 不是直接把目录名 Microsoft-Decision-1 当成自己部署的名字。 |
| 响应 model | 底层模型名，例如 microsoft-decision-1 | 与请求 model 不同是正常行为，不应触发适配错误。 |
| API Key 认证 | `api-key: $AZURE_API_KEY` | 不要把这个 API Key 自动改写为 Bearer。 |
| Entra 认证 | `Authorization: Bearer $AZURE_ENTRA_TOKEN` | 访问令牌不是长期 Key；需要到期刷新。 |
| Entra scope | `https://cognitiveservices.azure.com/.default` | Python Azure Identity 使用该 scope；CLI 获取 resource 对应 token。 |
| 部署类型 | GlobalStandard；部分区域支持 DataZoneStandard | Global 不是“只在所选区域处理”；区域/数据域治理应单独验证。 |

身份、路径与部署语义均据 Microsoft Learn。[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")

### 6.2 文档支持的请求子集

Microsoft · 文档确认的请求子集

```typescript
// “官方示例可确认的安全子集”，不是微软公布的机器可读完整 JSON Schema。
type MicrosoftRequest = {
  model: string; // 自己的 Foundry deployment name
  state: string | JsonObject;
  questions: Record<string, MicrosoftQuestion>;
};
type MicrosoftQuestion =
  | { type: "noul"; instructions: string;
      criteria?: { true: string; false: string } }
  | { type: "choice"; instructions: string;
      criteria: Record<string, string> }
  | { type: "score"; instructions: string; criteria: string[] };
// 不把 state 数组、instructions/criteria 的 null / object / array、
// 省略 instructions 或单边 noul criteria，未经证据地扩展成微软支持。
```

| 字段 | 公开确认程度 | 尚不能补充成事实的部分 |
| --- | --- | --- |
| model / state / questions | 官方调用示例均提供；state 支持文本和 JSON；questions 为命名对象 | 是否接受 state 顶层数组 / number / bool / null，未取得正式验证 Schema。 |
| noul | type、instructions；criteria 可选，说明 true / false | 可否只给单边 criteria、instructions 可否省略/为 null/为结构化内容，未确认。 |
| choice | criteria 是候选名到描述的 map；返回选项及各项概率 | 候选数硬上限；描述是否可为 null / object / array，未确认。 |
| score | criteria 是有序标准；分数是索引加权结果并有每级概率 | 等级数上限、单级是否合法、复杂 JSON 标准是否支持，未确认。 |
| 扩展参数 | 指南没有列出 assets、box、cache、temperature、stream | 不能将“未列出”全部表述为服务端已验证拒绝；安全做法是不发送。 |
| 模型能力 | 文本 / JSON 判断；32,768 token 上下文；模型卡标为 Preview | 不是支持图片的通用多模态接口。 |

32,768 来自模型卡；不将模型上下文直接等同于整个 HTTP 包大小。[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[M2\]](#source-M2 "Microsoft Foundry · 模型卡")

### 6.3 响应字段与客户端兼容读取

Microsoft · 兼容读取模型，不冒充官方 required / optional 清单

```typescript
// 下列为公开语义 + 兼容读取模型，不是 required/optional 的官方声明。
type MicrosoftResponseReadModel = {
  model: string;
  answers: Record<string, MicrosoftAnswerReadModel>;
  usage: { [key: string]: unknown }; // Learn 确认 usage；未给出完整字段约束
};
type MicrosoftAnswerReadModel =
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string;
      probabilities: Record<string, number>;
      confidence?: number }
  | { type: "score"; score: number;
      probabilities: Record<string, number>;
      confidence?: number; legend?: Record<string, string> };
// confidence / legend 的存在由微软站点文章检索摘要补充支持，
// 但完整 Reference 未公开，因此客户端暂按可缺失处理。
// usage.input_tokens / output_tokens 在预期 System One 形状中读取，
// 不能把客户端的宽松容错定义误称为厂商的正式 Schema。
```

Learn 明确了顶层 model / answers / usage，以及 noul 概率、choice 选择与各选项概率、score 值与各等级概率。微软官方站点入门文章的检索摘要还提到 confidence 与 legend；原资料仅取得该文章的检索摘要，这两个字段的必填性、nullability 和精确公式仍待核验。[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[M5\]](#source-M5 "Microsoft Community Hub · Getting started")

### 6.4 API Key 调用示例

Microsoft · 从环境变量绑定资源与 deployment

```bash
set -eu
: "${AZURE_API_KEY:?请先在环境变量中设置 API Key}"
: "${FOUNDRY_RESOURCE_ENDPOINT:?请设置资源根端点，不是项目端点}"
: "${DEPLOYMENT_NAME:?请设置已部署的模型名称}"
cat > microsoft.request.json <<'JSON'
{
  "model": "YOUR_DEPLOYMENT_NAME",
  "state": {
    "ticket_id": "T-20261026-001",
    "message": "同一笔订单被扣了两次款。我已经联系三次了，今天还没解决。",
    "order": {
      "id": "O-10086",
      "currency": "CNY",
      "amount": 299,
      "payment_records": [
        {
          "transaction_id": "TX-1",
          "status": "captured",
          "amount": 299
        },
        {
          "transaction_id": "TX-2",
          "status": "captured",
          "amount": 299
        }
      ]
    },
    "customer_contact_count": 3
  },
  "questions": {
    "billing_related": {
      "type": "noul",
      "instructions": "这张工单是否涉及支付、扣款、账单或退款问题？",
      "criteria": {
        "true": "涉及支付、扣款、账单或退款。",
        "false": "仅涉及产品功能、使用方法或账号登录，不涉及资金。"
      }
    },
    "team": {
      "type": "choice",
      "instructions": "根据主要问题，选择最应该负责处理的团队。",
      "criteria": {
        "billing": "支付、重复扣款、账单和退款问题。",
        "technical": "软件缺陷、系统报错和服务中断。",
        "support": "产品使用方法、一般咨询和账号协助。"
      }
    },
    "urgency": {
      "type": "score",
      "instructions": "按照以下有序标准评估处理优先级。",
      "criteria": [
        "一般咨询，可按正常队列处理。",
        "重复联系或已造成经济影响，需要优先处理。",
        "服务全面中断或存在明确安全风险，需要立即处理。"
      ]
    }
  }
}
JSON
python3 - <<'PY'
import json, os
p="microsoft.request.json"
with open(p, encoding="utf-8") as f: body=json.load(f)
body["model"]=os.environ["DEPLOYMENT_NAME"]
with open(p,"w",encoding="utf-8") as f: json.dump(body,f,ensure_ascii=False)
PY

curl --silent --show-error --fail-with-body --connect-timeout 10 --max-time 90 \
  --request POST "${FOUNDRY_RESOURCE_ENDPOINT%/}/providers/microsoft/v1/systemone" \
  --header "api-key: $AZURE_API_KEY" \
  --header 'Content-Type: application/json' \
  --data-binary @microsoft.request.json \
  --dump-header microsoft.response.headers \
  --output microsoft.response.body

cat microsoft.response.body
```

### 6.5 同一请求切换为 Entra ID

Microsoft · Entra 认证；二选一，不同时提交两套凭证

```bash
# 需要已安装 Azure CLI，并已用 az login 登录有权限的身份。
export AZURE_ENTRA_TOKEN="$(az account get-access-token   --resource https://cognitiveservices.azure.com   --query accessToken --output tsv)"

# microsoft.request.json 沿用上一例已写入真实 deployment name 的文件。
curl --silent --show-error --fail-with-body --connect-timeout 10 --max-time 90   --request POST "${FOUNDRY_RESOURCE_ENDPOINT%/}/providers/microsoft/v1/systemone"   --header "Authorization: Bearer $AZURE_ENTRA_TOKEN"   --header 'Content-Type: application/json'   --data-binary @microsoft.request.json   --dump-header microsoft.entra.response.headers   --output microsoft.entra.response.body
```

认证命令、资源 scope 与路径依据官方指南。[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")

**Microsoft 响应形状示例**

confidence / legend 与 token 子字段用于展示兼容读取的预期，不代表已核实它们的 required / nullable 或全部服务端约束。正式上线前应使用自己的部署保存一次原始响应并建立契约测试。

Microsoft · illustrative expected shape；非实测、非完整验证 Schema

```json
{
  "model": "microsoft-decision-1",
  "answers": {
    "billing_related": {
      "type": "noul",
      "noul": 0.98
    },
    "team": {
      "type": "choice",
      "choice": "billing",
      "confidence": 0.91,
      "probabilities": {
        "billing": 0.94,
        "technical": 0.02,
        "support": 0.04
      }
    },
    "urgency": {
      "type": "score",
      "score": 1.1,
      "confidence": 0.7,
      "legend": {
        "0": "一般咨询，可按正常队列处理。",
        "1": "重复联系或已造成经济影响，需要优先处理。",
        "2": "服务全面中断或存在明确安全风险，需要立即处理。"
      },
      "probabilities": {
        "0": 0.05,
        "1": 0.8,
        "2": 0.15
      }
    }
  },
  "usage": {
    "input_tokens": 320,
    "output_tokens": 3
  }
}
```

### 6.6 接入特点

**工程解读：**微软最显著的差异在部署资源层，而非重新发明三种问题类型。应用绑定稳定 deployment name，平台负责身份、权限、数据域和资源配额；同一业务请求可以在受控部署上执行。代价是首次接入需要部署与 RBAC 配置，不能只凭模型名和普通公网 Key 调用。

<span id="perplexity"></span>



## Perplexity：请求与执行语义

主模型和 Flash 使用同一 Schema，但不是同一种多题执行方式。

依据官方 OpenAPI `POST https://api.perplexity.ai/v1/decisions`；`Authorization: Bearer $PERPLEXITY_API_KEY`。URL 相似不代表与 OpenAI 兼容。[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P2\]](#source-P2 "Perplexity · Decisions API reference")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 7.1 请求字段

Perplexity · 顶层仅三个字段；所有问题分支

```typescript
type PerplexityRequest = {
  model: string;
  state: Content;
  questions: Record<string, PerplexityQuestion>;
}; // 禁止未知顶层字段 additionalProperties: false

type PerplexityQuestion =
  | { type: "noul";
      instructions?: Content | null;
      criteria?: { true?: Content | null; false?: Content | null } | null }
  | { type: "choice";
      instructions?: Content | null;
      criteria: Record<string, Content | null> }
  | { type: "score";
      instructions?: Content | null;
      criteria: Content[] };
// noul 还必须满足 instructions / criteria 至少提供一个有效定义。
// state 内部可以嵌入下列对象；只接受 data URL，不抓取 HTTP(S) 图片。
type PerplexityImage = {
  type: "image_url";
  image_url: { url: string };
};
```

| 字段路径 | 必填 / 空值 | 边界与语义 |
| --- | --- | --- |
| model | 必填 string | 主模型 `pplx-decider-v1.2`；轻量 `pplx-decider-flash-v1.2`；两套 latest 别名。 |
| state | 必填 Content，不能顶层 null | string / object / array；可在任意嵌套位置放图片 part。 |
| questions | 必填 map | 1–128 题；key 必须非空。 |
| noul.instructions / criteria | Schema 可选/可 null，但有额外语义验证 | 至少有一个有效定义；两者都不提供返回 400。 |
| noul.criteria.true / false | 可省略或 null | Content | null；用于明确二元标准。 |
| choice.instructions | 可省略或 null | Content | null。 |
| choice.criteria | 必填，1–255 项 | string key → Content | null；null 描述允许只用标签表达。 |
| score.instructions | 可省略或 null | Content | null。 |
| score.criteria | 必填，1–10 级 | Content\[\]，元素不可 null；1 级退化为恒定 score=0，建议 ≥2。 |
| 其他顶层字段 | 禁止 | 额外传 assets / input / temperature / stream 等都会违反该端点顶层 Schema。 |

旧名 `pplx-decider-v1.1-27b` / `pplx-decider-v1-27b` 仍可被接受，但文档说明它们路由到 v1.2，**旧名字并不意味着锁定旧权重**。[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 7.2 响应与 JSON 错误

Perplexity · 三种答案 + usage + JSON 错误体

```typescript
type PerplexityResponse = {
  model: string; // 原样回显请求的 model，不能据此识别 latest 解析版本
  answers: Record<string, PerplexityAnswer>;
  usage: { input_tokens: number; output_tokens: number };
};
type PerplexityAnswer =
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string; confidence: number;
      probabilities: Record<string, number> }
  | { type: "score"; score: number; confidence: number;
      legend: Record<string, Content>; probabilities: Record<string, number> };

type PerplexityErrorResponse = {
  error: {
    message: string;
    type: string;
    code?: string | number | null;
    param?: string | null;
  };
}; // 只用于返回 JSON 的错误；404/405 可以空体，504 可以 HTML。
```

| 字段 | 语义 | 区别 |
| --- | --- | --- |
| model | 原样回显请求中的 model | 不像 Jev 可解析别名，也不像微软回传底层模型。 |
| answers | 与问题名一一对应的 map | 没有 OpenAI 的第四种 refusal answer 契约。 |
| noul | yes / true 概率 | 无单独 confidence 字段。 |
| choice.confidence | 从完整候选分布推导 | 不是 p\_max；公式后文列出。 |
| score.legend | 字符串索引 → 请求中的标准内容 | 与 probabilities 使用同一组索引；score 是加权索引。 |
| usage | input\_tokens 与 output\_tokens | 多题分组会改变输入计数；主模型与 Flash 不同。 |
| error.code | 可缺失，或 string / integer / null | 程序按 HTTP status 分支；不能强制 cast 成 int。 |
| error.param | 可缺失或 null；Schema 也允许 string | 具体 error 不保证含该字段。 |

成功与错误分支以 OpenAPI 为准。[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 7.3 多模态、题量与分组限制

| 项目 | 公开规则 | 与其他家的区别 |
| --- | --- | --- |
| 图片形式 | state 内 `{type:"image_url",image_url:{url:"data:…"}}` | 这不是 OpenAI Decisions 的 input\_image + image\_url:string。 |
| 图片来源 | 只接收 PNG / JPEG / WebP 的 base64 data URL | HTTP(S) 图片 URL 返回 400；服务端不替用户抓取图片。 |
| 图片数量 | 每题最多 8 张 | 不是顶层 assets map。 |
| 图片尺寸 | 每图不超过 2,048 个 32×32 tiles | 建议按向上取整 tile 数保守预检；超大图可能超时 504，而不是及时 400。 |
| 体积 / token | 请求体 ≤32 MiB；state（含图）+ 任一题低于 256K token | 全部题装不下时主模型分组；不是无条件整体拒绝。 |
| 主模型 v1.2 | 同组各题看到 state 和其他题；state 按组计费 | 组合本身可改变答案；超上下文后按连续组串行处理。 |
| Flash v1.2 | 多题分别处理；每题重新使用并计费 state | 不能因其单 token 便宜，就推断多题总价一定更低。 |

图片 tile 的实际规则以官方指南为准；“向上取整”是本文建议的保守客户端校验，不冒充服务端实现。[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")

### 7.4 cURL 请求与示例响应

Perplexity · 主模型 v1.2，同一业务状态与三题

```bash
set -eu
: "${PERPLEXITY_API_KEY:?请先在环境变量中设置 API Key}"
cat > perplexity.request.json <<'JSON'
{
  "model": "pplx-decider-v1.2",
  "state": {
    "ticket_id": "T-20261026-001",
    "message": "同一笔订单被扣了两次款。我已经联系三次了，今天还没解决。",
    "order": {
      "id": "O-10086",
      "currency": "CNY",
      "amount": 299,
      "payment_records": [
        {
          "transaction_id": "TX-1",
          "status": "captured",
          "amount": 299
        },
        {
          "transaction_id": "TX-2",
          "status": "captured",
          "amount": 299
        }
      ]
    },
    "customer_contact_count": 3
  },
  "questions": {
    "billing_related": {
      "type": "noul",
      "instructions": "这张工单是否涉及支付、扣款、账单或退款问题？",
      "criteria": {
        "true": "涉及支付、扣款、账单或退款。",
        "false": "仅涉及产品功能、使用方法或账号登录，不涉及资金。"
      }
    },
    "team": {
      "type": "choice",
      "instructions": "根据主要问题，选择最应该负责处理的团队。",
      "criteria": {
        "billing": "支付、重复扣款、账单和退款问题。",
        "technical": "软件缺陷、系统报错和服务中断。",
        "support": "产品使用方法、一般咨询和账号协助。"
      }
    },
    "urgency": {
      "type": "score",
      "instructions": "按照以下有序标准评估处理优先级。",
      "criteria": [
        "一般咨询，可按正常队列处理。",
        "重复联系或已造成经济影响，需要优先处理。",
        "服务全面中断或存在明确安全风险，需要立即处理。"
      ]
    }
  }
}
JSON

curl --silent --show-error --fail-with-body --connect-timeout 10 --max-time 90 \
  --request POST "https://api.perplexity.ai/v1/decisions" \
  --header "Authorization: Bearer $PERPLEXITY_API_KEY" \
  --header 'Content-Type: application/json' \
  --data-binary @perplexity.request.json \
  --dump-header perplexity.response.headers \
  --output perplexity.response.body

cat perplexity.response.body
```

**响应仅展示字段结构**

这份 JSON 故意使用与 Jev 相同的数值来突出形状一致；不意味着两家真实输出相同，也不意味着所有 confidence 的计算语义相同。

Perplexity · illustrative response

```json
{
  "model": "pplx-decider-v1.2",
  "answers": {
    "billing_related": {
      "type": "noul",
      "noul": 0.98
    },
    "team": {
      "type": "choice",
      "choice": "billing",
      "confidence": 0.91,
      "probabilities": {
        "billing": 0.94,
        "technical": 0.02,
        "support": 0.04
      }
    },
    "urgency": {
      "type": "score",
      "score": 1.1,
      "confidence": 0.7,
      "legend": {
        "0": "一般咨询，可按正常队列处理。",
        "1": "重复联系或已造成经济影响，需要优先处理。",
        "2": "服务全面中断或存在明确安全风险，需要立即处理。"
      },
      "probabilities": {
        "0": 0.05,
        "1": 0.8,
        "2": 0.15
      }
    }
  },
  "usage": {
    "input_tokens": 320,
    "output_tokens": 3
  }
}
```

### 7.5 接入特点

**工程解读：**核心三字段的协议减小了业务接入面；主模型利用共同状态批量完成相关判断，Flash 则更适合单题路径。看似与 Jev 同构的 JSON，需要在图片、上下文分组、模型回显和分数置信度上保留厂商能力标识。

<span id="multimodal"></span>



## 图片输入与定位

附真实图片夹具、请求生成器和 Jev multipart / box 示例。

“支持图片”至少涉及**放在哪、怎么编码、是否抓取 URL、是否需要开关、尺寸是否合规**五个维度。下面使用同一张 640×480 的合成测试图片，仅验证请求形状；没有调用模型。

![用于请求格式测试的白底红色色块](/images/fixtures/api-comparison-0.png)

### 共享测试夹具：fixture.png

问：主要实心色块是什么颜色？

候选：red / blue / green。图片和生成请求脚本都包含在示例包，也可从本 HTML 的附件区导出。

| 语义 | Jev | OpenAI Decisions | Microsoft-Decision-1 | Perplexity |
| --- | --- | --- | --- | --- |
| 放置位置 | assets map + 字符串占位引用 | user.content / 工具 output 的 part；问题 instructions 也可图片 | 不支持图片 | state 内任意深度的 image\_url part |
| base64 形式 | data\_base64，纯 base64 | image\_url 字符串，data URL | 不适用 | image\_url.url 字符串，data URL |
| 公网 URL | 未在本次核验的资产 Schema 中列出 URL 输入 | 支持公开 HTTP(S) 图片 URL | 不适用 | 明确不抓取，HTTP(S) URL 返回 400 |
| HTTP multipart | 支持 request JSON part + 图片 part | 本端点 Reference 使用 JSON | 不适用 | 本端点使用 JSON |
| 附加开关 | TypeSafe-Danger-Zone-Images: true | 没有对应开关字段 | 不适用 | 没有对应开关字段 |
| 定位框 | box，实验功能 | 未列 box 问题类型 | 未列 box | 未列 box |

字段必须按各自协议编码；同一个名为 image\_url 的字段也可能分别是字符串和对象。[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[J6\]](#source-J6 "TypeSafe · Images")[\[J7\]](#source-J7 "TypeSafe · Box")[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[M2\]](#source-M2 "Microsoft Foundry · 模型卡")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 8.1 生成可直接发送的三份图片请求

make\_image\_requests.py · 不含截断的 base64 占位，读取真实 PNG 字节

```python
#!/usr/bin/env python3
"""从同目录 fixture.png 构造三家真实图片请求；只生成文件，不联网。"""
from pathlib import Path
import base64, json
root = Path(__file__).resolve().parent
encoded = base64.b64encode((root / "fixture.png").read_bytes()).decode("ascii")
data_url = "data:image/png;base64," + encoded
q = {"type":"choice", "instructions":"图中主要的实心色块是什么颜色？",
     "criteria":{"red":"红色", "blue":"蓝色", "green":"绿色"}}
requests = {
 "jev.image.request.json": {
   "model":"jev-1.14.0", "state":{"photo":"asset_9b7b2940_fixture"},
   "assets":{"asset_9b7b2940_fixture":{"type":"image","format":"png","data_base64":encoded}},
   "questions":{"color":q}},
 "openai.image.request.json": {
   "model":"gpt-6-luna", "input":[{"role":"user","content":[
     {"type":"input_image","image_url":data_url,"detail":"auto"}]}],
   "questions":[{"name":"color","type":"choice","instructions":q["instructions"],
     "choices":[{"value":k,"description":v} for k,v in q["criteria"].items()]}]},
 "perplexity.image.request.json": {
   "model":"pplx-decider-v1.2", "state":{"photo":{"type":"image_url","image_url":{"url":data_url}}},
   "questions":{"color":q}}
}
for name, body in requests.items():
    (root/name).write_text(json.dumps(body, ensure_ascii=False, indent=2),encoding="utf-8")
    print(root/name)
print("Jev 调用还必须添加 TypeSafe-Danger-Zone-Images: true；本脚本没有发起调用。")
```

图片接口真实调用命令；会产生 API 费用

```bash
# 在 examples 目录执行；先生成三份包含完整 base64 的 JSON。
python3 make_image_requests.py

# Jev：这一行实验 Header 不可省略。
curl --silent --show-error --fail-with-body --max-time 90 \
  https://api.typesafe.ai/v1/systemone \
  -H "Authorization: Bearer $TYPESAFE_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'TypeSafe-Danger-Zone-Images: true' \
  --data-binary @jev.image.request.json

# OpenAI 和 Perplexity 可复用 Python 调用器保存原始响应。
python3 decision_compare.py --provider openai \
  --request openai.image.request.json --execute
python3 decision_compare.py --provider perplexity \
  --request perplexity.image.request.json --execute
```

### 8.2 Jev multipart 与 box 的文件绑定

jev.multipart.request.json · 图片占位与 multipart part 绑定

```json
{
  "model": "jev-1.14.0",
  "state": {
    "photo": "asset_demo_01"
  },
  "assets": {
    "asset_demo_01": {
      "type": "image",
      "part": "photo_part"
    }
  },
  "questions": {
    "red_region": {
      "type": "box",
      "instructions": "找到并圈出图中最大的红色实心色块。"
    }
  }
}
```

Jev multipart：让 cURL 自动生成 boundary

```bash
curl --silent --show-error --fail-with-body --max-time 90 \
  https://api.typesafe.ai/v1/systemone \
  -H "Authorization: Bearer $TYPESAFE_API_KEY" \
  -H 'TypeSafe-Danger-Zone-Images: true' \
  -F 'request=@jev.multipart.request.json;type=application/json' \
  -F 'photo_part=@fixture.png;type=image/png'
```

JSON part 名为 request，图片 part 必须正确绑定；不要手动设置没有 boundary 的 multipart Content-Type。未引用、重复绑定或缺失的 part 都应提前校验。box 坐标为相对于图像宽高的归一化边界。[\[J6\]](#source-J6 "TypeSafe · Images")[\[J7\]](#source-J7 "TypeSafe · Box")

<span id="agent-input"></span>



## Agent 轨迹、缓存与拒答

OpenAI 的消息、工具调用与输出分支按原生结构传入。

下面包含 developer 消息、用户输入、函数调用、对应函数结果、显式缓存断点及安全标识。查询结果作为字符串放在 function\_call\_output.output；该分支未声明 input\_json part。[\[O1\]](#source-O1 "OpenAI · Create a decision")

openai.tools.request.json · 完整有效结构

```json
{
  "model": "gpt-6-luna",
  "input": [
    {
      "role": "developer",
      "content": [
        {
          "type": "input_text",
          "text": "评估给定工单及只读查询结果。不要执行操作；仅判断已有证据。",
          "prompt_cache_breakpoint": {
            "mode": "explicit"
          }
        }
      ]
    },
    {
      "role": "user",
      "content": "请核对这笔订单是否可能重复扣款，并选择应负责的团队。"
    },
    {
      "type": "function_call",
      "call_id": "call_payment_001",
      "name": "lookup_payments",
      "arguments": "{\"order_id\": \"O-10086\"}"
    },
    {
      "type": "function_call_output",
      "call_id": "call_payment_001",
      "output": "{\"id\": \"O-10086\", \"currency\": \"CNY\", \"amount\": 299, \"payment_records\": [{\"transaction_id\": \"TX-1\", \"status\": \"captured\", \"amount\": 299}, {\"transaction_id\": \"TX-2\", \"status\": \"captured\", \"amount\": 299}]}"
    }
  ],
  "questions": [
    {
      "type": "predicate",
      "name": "billing_related",
      "instructions": "这张工单是否涉及支付、扣款、账单或退款问题？ 是：涉及支付、扣款、账单或退款。 否：仅涉及产品功能、使用方法或账号登录，不涉及资金。"
    },
    {
      "type": "choice",
      "name": "team",
      "instructions": "根据主要问题，选择最应该负责处理的团队。",
      "choices": [
        {
          "value": "billing",
          "description": "支付、重复扣款、账单和退款问题。"
        },
        {
          "value": "technical",
          "description": "软件缺陷、系统报错和服务中断。"
        },
        {
          "value": "support",
          "description": "产品使用方法、一般咨询和账号协助。"
        }
      ]
    }
  ],
  "prompt_cache_key": "support-review-v1",
  "prompt_cache_options": {
    "mode": "explicit",
    "ttl": "30m"
  },
  "safety_identifier": "demo-user-7f2c"
}
```

调用同一 Decisions 端点；不是 Responses 工具执行

```bash
python3 decision_compare.py --provider openai \
  --request openai.tools.request.json --execute
```

**从 usage 判断缓存命中**

固定 prompt\_cache\_key 不是内容缓存命中的保证；示例只缓存明确标出的稳定前缀。动态订单证据在后面，结果仍要按真实 usage 记录。安全标识应使用不透明值，而不是邮箱、手机号等直接标识。前者据 Reference；后者为本文隐私工程建议。[\[O1\]](#source-O1 "OpenAI · Create a decision")

### 逐题拒答的响应分支

仅示意“部分拒答”的合法结果分支；非上面工单的实测输出

```json
{
  "answers": [
    {
      "type": "refusal",
      "name": "billing_related"
    },
    {
      "type": "choice",
      "name": "team",
      "choice": "support",
      "confidence": 0.5,
      "probabilities": [
        {
          "value": "billing",
          "probability": 0.2
        },
        {
          "value": "technical",
          "probability": 0.1
        },
        {
          "value": "support",
          "probability": 0.7
        }
      ]
    }
  ],
  "model": "gpt-6-luna",
  "usage": {
    "input_tokens": 120,
    "input_tokens_details": {
      "cache_write_tokens": 0,
      "cached_tokens": 0
    },
    "output_tokens": 0,
    "output_tokens_details": {
      "reasoning_tokens": 0
    },
    "total_tokens": 120
  }
}
```

拒答不应转换成 `probability=0` 或某个默认类别。**拒答、低置信、不知道、HTTP 错误、业务拒绝**应在应用内部保留成不同状态。OpenAI 明确支持逐题 refusal；其他三家本次核验的答案 union 没有等价的原生分支，可用业务候选 cannot\_tell 表达证据不足，但它不等于系统安全拒答。[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

<span id="semantics"></span>



## 概率、分数与置信度

同名字段可能具有不同的数学含义。

同名字段容易被误读：把 `confidence` 当成“答案正确率”，或以为四家可以共享一个阈值。下面使用**人工概率分布**做数学对照，不是模型质量评测。

### 10.1 Noul / Predicate：肯定概率

noul / probability 表示 P(yes)。0.02 可以是很确定的“否”；0.50 才是两边接近。Jev 官方给出的可选对称统计量为 `|2p−1|`，但它不是原生 noul 响应字段。[\[J5\]](#source-J5 "TypeSafe · Noul")[\[J9\]](#source-J9 "TypeSafe · Confidence")[\[O2\]](#source-O2 "OpenAI · Decisions guide")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")

### 10.2 Choice：最大概率与 confidence

Jev 与 Perplexity 已公布的 Choice 公式

```text
n = 选项数（此处 n > 1）
p_max = max(probabilities)
confidence = (p_max - 1/n) / (1 - 1/n)

例：3 个候选的概率 [0.80, 0.15, 0.05]
p_max = 0.80
confidence = (0.80 - 1/3) / (1 - 1/3) = 0.70
```

Jev 和 Perplexity 的 Choice 公式一致；Perplexity 还明确了仅一个候选时 confidence=1。Jev 官方示例公式本身没有处理 n=1 的分母问题，不能仅凭该代码替它断言单候选的服务端返回。OpenAI 与微软的精确 confidence 计算规则，本次没有找到同等明确的公开公式。[\[J9\]](#source-J9 "TypeSafe · Confidence")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 10.3 Score：两种置信度公式

同一分布、同一 score，不同 confidence

```text
共同部分：
  分值 s = Σ(i * p_i)
  m = argmax_i(p_i)
  spread = Σ(p_i * |i - m|)

Jev：
  baseline_J = (1/n) * Σ|i - (n-1)/2|  // 相对量表中点
  confidence_J = max(0, 1 - spread / baseline_J)

Perplexity：
  baseline_P = (1/n) * Σ|i - m|        // 相对概率最大等级
  confidence_P = max(0, 1 - spread / baseline_P)
  单等级时明确取 1

反例：p = [0.05, 0.15, 0.80]，n=3，m=2
  score = 0*0.05 + 1*0.15 + 2*0.80 = 1.75
  spread = 0.05*2 + 0.15*1 = 0.25
  baseline_J = 2/3 -> confidence_J = 0.625
  baseline_P = 1   -> confidence_P = 0.750
```

两个公式直接来自各自官方定义；算例为本文计算。[\[J9\]](#source-J9 "TypeSafe · Confidence")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

| 量 | Jev | Perplexity | OpenAI / Microsoft |
| --- | --- | --- | --- |
| 概率 \[0.05,0.15,0.80\] 的期望分数 | 1.75 | 1.75 | 按其索引期望语义也是 1.75；与 confidence 无关。 |
| 同分布 score confidence | 0.625 | 0.750 | 缺少明确公式，不代填，不从样例反推。 |
| 跨厂商直接共用 confidence≥0.7 | 该例不通过 | 该例通过 | 无法仅凭字段名判断兼容。 |

**适配层建议：保留分布，再做自己的校准**

保留 vendor\_confidence 和原始 probabilities；业务层可统一计算 top probability、margin、熵、标准化期望分数或已校准风险值。统一统计量仍不等于统一真实错误率，需要在目标业务标签集上校准。不要修改供应商原始字段使它看起来“兼容”。

### 10.4 Score：等级索引与业务数值

把等级 label 写成“0、10、100”，并不会把底层索引变成 0、10、100；默认仍是 0、1、2。需要业务自定义代价时，应用根据概率另算 `E[cost]=Σpᵢ·cᵢ`，并与原始 score 分开命名。[\[J4\]](#source-J4 "TypeSafe · Score")[\[O2\]](#source-O2 "OpenAI · Decisions guide")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")

<span id="batching"></span>



## 合批、计费与模型版本

一份 HTTP 请求 ≠ 一次模型前向 ≠ 一次 state 计费。

| 维度 | Jev | OpenAI | Microsoft | Perplexity |
| --- | --- | --- | --- | --- |
| 一份请求共享事实 | state | input | state | state |
| 公开题量 | 无独立数目上限声明，受上下文约束 | 1–400 | 未公开硬上限 | 1–128 |
| 是否保证题目统计独立 | 本次无此保证 | 指南将同次题目作为独立查询；不支持答案间串行依赖 | 本次无此保证 | 主模型明确互相可见；Flash 逐题 |
| 能否把上一题结果当下一题输入 | 需要应用编排下一请求 | 需要应用编排下一请求 | 需要应用编排下一请求 | 同组互相可见也不是显式答案依赖工作流 |
| 输入超出上下文如何处理 | 超限错误；不要假设自动分组 | 以接口限制为准；本次未确认自动分组契约 | 模型 32,768；完整超限策略未公开 | 主模型按连续题组拆分；单题仍超则 400 |
| 一次上传是否只计费一次 state | 不能仅从上传次数推断 | 看实际 usage / cache 信息 | 看实际 usage / 部署计费 | 主模型每组一次；Flash 每题一次 |
| 最新别名可否用于可回放评测 | 返回实际模型名可帮助追踪；仍需保存请求 | 保存请求和返回 model，不臆造快照版本 | 同时保存 deployment、返回 model、部署版本配置 | 响应回显别名不提供解析后版本；优先显式 v1.2 |

协议与执行行为依据各家文档；“无此保证 / 未确认”表示本次缺少公开证据，不表示功能必然不存在。[\[J1\]](#source-J1 "TypeSafe · System One API")[\[J8\]](#source-J8 "TypeSafe · Models")[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[O2\]](#source-O2 "OpenAI · Decisions guide")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[M2\]](#source-M2 "Microsoft Foundry · 模型卡")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

**按分组规则估算输入费用**

按 Perplexity 官方公布的主模型 / Flash 输入价与分组规则，若 state 约 10K token、3 道短题且主模型可同组处理，则 Flash 约处理 30K state token，主模型约 10K。忽略题目开销，尽管 Flash 单 token 价为一半，总输入费仍约为主模型的 1.5 倍。这是按规则推算，不是本次账单实测。[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")

**工程建议：**把 question\_set\_version 和 batch\_composition 写入评测结果；固定选项顺序与题目组合，分别测单题、同状态多题、长上下文分组。不要仅保留 model 与平均延迟。

<span id="errors"></span>



## 错误与重试

覆盖空响应、HTML 错误、逐题拒答与重试计费。

成功结构只是接口契约的一半。客户端必须先处理 HTTP / Content-Type，再处理业务 answer。以下将厂商已明确列出的状态与本文恢复策略分开。

| 情况 | Jev | OpenAI | Microsoft | Perplexity |
| --- | --- | --- | --- | --- |
| 输入错误 | 400；Schema 验证 422 | 平台常见 400；按实际 error 返回检查 | 400；定义/部署不支持也可能 422 | 400；未知字段、模型、图片 URL 等 |
| 认证 / 权限 | 401 | 平台 401 / 403 | 401 / 403，涉及 Entra / RBAC | 401；x-api-key 不能替代 Bearer |
| 路径 / 方法 | 以官方端点为准 | 不要使用 chat/completions / Responses 路径 | 404 可为资源端点或路径错误 | 404 可空体；405 可空体并含 Allow: POST；避免多一个尾斜杠 |
| 载荷 / 编码 | 413；不支持内容编码 415 | 不要从单字段长度推断请求体无限 | 未找到独立完整载荷限额 | 413；32 MiB 请求体限制 |
| 限流 | 429 | 429；区分速率与额度不足 | 429，部署配额约束 | 429，Retry-After 可用 |
| 过载 / 超时 | 529 过载；其他网络故障也需处理 | 平台 500 / 503 等 | 不以指南未列 5xx 推断绝不会发生 | 5xx；504 可能是 HTML |
| 业务拒答 | 未定义通用 refusal answer | 200 中单题 type=refusal | 未定义通用 refusal answer | 未定义通用 refusal answer |

HTTP 状态事实来自各家错误指南；恢复策略为工程建议。[\[J10\]](#source-J10 "TypeSafe · Errors")[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[O3\]](#source-O3 "OpenAI · Error codes")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 12.1 各家的错误体格式

错误解析模型；不把网关 HTML 当 JSON

```typescript
// Jev：公开的错误结构摘要
// 400：detail 是字符串或对象。
type JevBadRequest = { detail: string | Record<string, unknown> };
// 422：ValidationError 元素给出定位路径与类型；detail 可省略。
type JevValidationError = {
  detail?: { loc: (string | number)[]; msg: string; type: string }[];
};

// Perplexity：JSON 错误分支
// code 可以缺失、string、integer 或 null。
type PplxError = {
  error: { message: string; type: string;
           code?: string | number | null; param?: string | null };
};

// OpenAI / Microsoft：不要把某张 guide 的示例误认为所有错误的完整 schema。
// 实现上保留 HTTP status、Content-Type、原始 body、请求追踪 Header；
// JSON 解析失败时仍能报告错误，不因二次异常丢掉原始诊断。
```

Jev 字段据 OpenAPI；Perplexity 明确列有非 JSON 错误。[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[J10\]](#source-J10 "TypeSafe · Errors")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 12.2 超时、重试与配额

| 控制点 | 建议 | 理由 / 事实边界 |
| --- | --- | --- |
| 非重试错误 | 400 / 401 / 403 / 404 / 405 / 413 / 415 / 422 默认不自动重试 | 先修配置、输入或认证。重发同样坏请求不会变好。 |
| 可能重试 | 429、暂时性 5xx / Jev 529 | 限次数指数退避 + 抖动；尊重 Retry-After；不把余额不足当暂时限流。 |
| 网络超时 | 不自动推断“服务端没执行” | 请求可能已完成但响应丢失；重试可能重复计费。本文脚本默认不自动重试。 |
| 请求关联 | 保存 request\_id 类 Header 和本地 request SHA-256 | 不假设 JSON 顶层必有 id / created / object。 |
| Perplexity 配额 | 默认组织 10 RPS；主 / Flash 共享；另有各自 token 配额 | 具体配额和升配以账户为准；响应有 x-ratelimit-\*；429 的 Retry-After 以秒计。 |
| Microsoft 配额 | 以 GlobalStandard / DataZoneStandard 的层级和实际部署分配为准 | 官方表列多层级请求配额；不要硬编码成所有 Azure 账户同一上限。 |
| 长任务取消 | 应用侧停止等待不等于服务端取消成功 | 没有在这四个同步端点中核验到统一的取消作业契约，不虚构 cancel API。 |

Perplexity 和 Microsoft 的配额说明有公开依据；退避、日志和取消语义处理属于本文工程建议。[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[M3\]](#source-M3 "Microsoft Learn · Quotas and limits")

<span id="mapping"></span>



## 字段映射与适配器

设计理念归纳 + 对企业级 Decision Runtime 的直接影响。

| 内部业务概念 | Jev | OpenAI | Microsoft | Perplexity | 迁移风险 |
| --- | --- | --- | --- | --- | --- |
| 证据 | state | input / messages / parts | state | state | 只有 OpenAI 原生有 role / call\_id 的输入 union；压为 JSON 可能损失显式角色语义。 |
| 题目 ID | questions 的 key | questions\[\].name 可省略；顺序稳定 | questions 的 key | questions 的 key | OpenAI 不应只按 name 读结果；无 name 时保留 index。 |
| 二元问题 | noul | predicate | noul | noul | Jev / Pplx 的 true / false criteria 应合并到 OpenAI instructions；转换并非字节等价。 |
| 二元结果 | noul | probability | noul | noul | 方向是 yes，不是 certainty。 |
| 分类标准 | criteria map | choices\[\] | criteria map | criteria map | true 与 "true" 不可统一 stringify 成同一个 key。 |
| 等级标准 | criteria\[\] | levels\[\] | criteria\[\] | criteria\[\] | OpenAI label 与 description 分离；其他家的 Content 可能是结构化对象。 |
| 等级分布 | probabilities map + legend | {value,label,probability}\[\] | 语义明确；完整验证 Schema 未确认 | probabilities map + legend | 使用整数索引排序，而非任意字典序；读取时保留原 rubric。 |
| 置信度 | vendor confidence | vendor confidence | vendor confidence（完整契约未核实） | vendor confidence | 不要做字段改名后就共用阈值；Score 公式已知存在不同。 |
| 模型身份 | 别名可解析 | 使用模型 | 部署名 → 底层模型 | 请求 model 回显 | requested / returned / resolved/version 四类信息要区分。 |
| 拒答 | 未定义标准分支 | refusal | 未定义标准分支 | 未定义标准分支 | 不能用 0 概率、other 类别或空值偷偷替代。 |
| 图片 | assets + placeholder | input\_image part | 不支持 | image\_url part | 需要真转换，不能仅改一个字段名。 |
| usage | input / output | input / cache read+write / output / reasoning / total | 公共文档确认 usage，子字段约束未完整公开 | input / output | 不能把全部 token 计数简单拼进同一价格公式。 |

字段映射以原厂契约为依据；最后一列是本文对迁移风险的工程分析。[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[J9\]](#source-J9 "TypeSafe · Confidence")[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[M2\]](#source-M2 "Microsoft Foundry · 模型卡")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 13.1 建议的内部结果契约

工程建议：保留类型、证据、版本和原始输出，不统一抹平差异

```typescript
type NormalizedDecision = {
  provider: "jev" | "openai" | "microsoft" | "perplexity";
  question_id: string;
  question_index: number;
  question_contract_version: string;
  status: "answered" | "refused" | "error";
  kind: "binary" | "choice" | "score" | "box";
  value: unknown;
  probabilities: { value: string | boolean | number; probability: number }[];
  vendor_confidence: number | null;
  // 缺少公开语义或版本证据时存 null，不能用请求别名冒充解析版本。
  requested_model: string;
  returned_model: string | null;
  resolved_model_version: string | null;
  request_fingerprint: string;
  raw_answer: unknown;
};
```

### 13.2 按厂商能力保留扩展字段

**建议采用能力协商：**基础层只抽象 state / evidence、问题、结果；扩展层显式声明 `native_messages`、`image_data_url`、`image_remote_url`、`box`、`cache_breakpoints`、`per_question_refusal` 等能力。模型不支持时在本地报错；图片和 tool\_call 结构应保留。

### 13.3 决策结果与执行授权

工单被判为 billing、退款条件可能成立、建议某工具执行，仍只是模型结果。实际写库、退款、发消息或访问敏感数据应由确定性权限、额度、幂等、审批和业务 Policy 决定。把概率阈值与业务动作分层，可在换供应商、调阈值或回放评测时保持执行边界稳定。

**适配层与业务层的职责**

业务契约 → Provider Adapter → 原始响应留存 → 结果校验 / 校准 → Policy → 执行器。不要把模型厂商协议直接透传到领域服务，也不要在适配器里藏业务权限规则。

<span id="runnable"></span>



## 对比脚本与运行方式

四家请求、原始响应留存、失败解析；默认不联网。

随附 Python 3.10+ 脚本仅依赖标准库。**默认 dry-run**，只预览请求并隐藏密钥；加 `--execute` 才实际调用。它保存每次请求指纹、HTTP 状态、响应 Header、原始 body、耗时与 usage，不把人工示例写成实测记录。

运行步骤

```bash
# 在解压后的 examples 目录执行。
python3 -m unittest -v test_examples.py
python3 decision_compare.py --provider all       # 默认不联网

# 通过安全方式注入 Key 后，才运行下列付费调用：
python3 decision_compare.py --provider jev --execute
python3 decision_compare.py --provider openai --execute
python3 decision_compare.py --provider microsoft --execute
python3 decision_compare.py --provider perplexity --execute

# 对比 Pplx Flash（model 参数仅用于单家）：
python3 decision_compare.py --provider perplexity \
  --model pplx-decider-flash-v1.2 --execute

# 输出目录：runs/<UTC时间>-<provider>/
#   request.json        真实请求（不含 Header 中的凭证）
#   response.body       原始响应；可能是 JSON / HTML / 空体
#   metadata.json       状态、耗时、模型名、usage、白名单 Header
#   normalized.json     成功且通过基础结构校验后的结果
```

| 供应商 | 环境变量 | 说明 |
| --- | --- | --- |
| Jev | TYPESAFE\_API\_KEY | 原厂 TypeSafe Key。 |
| OpenAI | OPENAI\_API\_KEY | 需有对应模型/端点权限。 |
| Microsoft | FOUNDRY\_RESOURCE\_ENDPOINT、DEPLOYMENT\_NAME；AZURE\_API\_KEY 或 AZURE\_ENTRA\_TOKEN | 只填资源根端点；脚本优先使用已有 Entra token，不负责续期。 |
| Perplexity | PERPLEXITY\_API\_KEY | 不使用 x-api-key。 |

**安全与测试边界**

脚本拒绝跟随 HTTP 重定向，日志不保存认证 Header；但请求正文可能包含业务隐私，真实接入时必须脱敏并保护输出目录。脚本是研究用参考，不是完整 SDK：未实现账户配额调度、重试、概率校准或全量 Schema 校验。

decision\_compare.py · 完整源码（可复制或从附件区导出）

decision\_compare.py · 完整源码（可复制或从附件区导出）

```python
#!/usr/bin/env python3
"""四家官方 API 同题调用。默认只预览；加 --execute 才发起付费请求。
Python 3.10+，仅标准库。请求来自同目录的 *.request.json。
不自动重试，以免网络超时后重复计费；按原样保存响应供契约核验。
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

HERE = Path(__file__).resolve().parent
PROVIDERS = ("jev", "openai", "microsoft", "perplexity")
ENDPOINTS = {
    "jev": "https://api.typesafe.ai/v1/systemone",
    "openai": "https://api.openai.com/v1/decisions",
    "perplexity": "https://api.perplexity.ai/v1/decisions",
}
KEYS = {"jev": "TYPESAFE_API_KEY", "openai": "OPENAI_API_KEY",
        "perplexity": "PERPLEXITY_API_KEY"}
SAFE_HEADERS = {"content-type", "retry-after", "x-request-id", "request-id",
                "apim-request-id", "x-ms-request-id", "x-ratelimit-limit",
                "x-ratelimit-remaining", "x-ratelimit-used", "x-ratelimit-reset"}

class NoRedirect(HTTPRedirectHandler):
    """凭证绝不跟随 HTTP 重定向到其他主机。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"缺少环境变量 {name}")
    return value

def endpoint_for(provider: str, execute: bool) -> str:
    if provider != "microsoft":
        return ENDPOINTS[provider]
    root = os.environ.get("FOUNDRY_RESOURCE_ENDPOINT", "").strip().rstrip("/")
    if not root and not execute:
        return "https://YOUR_RESOURCE.services.ai.azure.com/providers/microsoft/v1/systemone"
    if not root:
        raise ValueError("缺少 FOUNDRY_RESOURCE_ENDPOINT")
    parsed = urlsplit(root)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Foundry 资源必须是没有内嵌凭证的 HTTPS URL")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("请使用 Foundry 资源根端点，不含 /api/projects 或 /openai 等路径")
    return root + "/providers/microsoft/v1/systemone"

def headers_for(provider: str, execute: bool) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider == "microsoft":
        token = os.environ.get("AZURE_ENTRA_TOKEN", "").strip()
        if token:
            headers["Authorization"] = "Bearer " + (token if execute else "<redacted>")
        else:
            headers["api-key"] = required("AZURE_API_KEY") if execute else "<redacted>"
    else:
        headers["Authorization"] = "Bearer " + (required(KEYS[provider]) if execute else "<redacted>")
    return headers

def load_payload(provider: str, request_file: Path | None, model: str | None,
                 execute: bool) -> dict:
    path = request_file or HERE / f"{provider}.request.json"
    with path.open(encoding="utf-8") as f:
        payload = json.load(f)
    if not isinstance(payload, dict):
        raise ValueError("请求根必须是 JSON object")
    if provider == "microsoft":
        dep = model or os.environ.get("DEPLOYMENT_NAME")
        if not dep and execute and payload.get("model") == "YOUR_DEPLOYMENT_NAME":
            raise ValueError("请设置 DEPLOYMENT_NAME，或在请求文件中写入真实部署名称")
        if dep:
            payload["model"] = dep
    elif model:
        payload["model"] = model
    # allow_nan=False 明确禁止 NaN / Infinity；服务端还有各自的完整校验。
    json.dumps(payload, ensure_ascii=False, allow_nan=False)
    return payload

def normalize(provider: str, payload: dict, response: object) -> list[dict]:
    """仅归一化可观察结果；不统一 confidence 公式，不丢弃 typed value。"""
    if not isinstance(response, dict):
        raise ValueError("成功响应不是 JSON object")
    answers = response.get("answers")
    if provider == "openai":
        if not isinstance(answers, list) or len(answers) != len(payload["questions"]):
            raise ValueError("OpenAI 答案数量/容器与请求不一致")
        items = [(payload["questions"][i].get("name") or f"question:{i}", a)
                 for i, a in enumerate(answers)]
    else:
        if not isinstance(answers, dict):
            raise ValueError("answers 应为对象")
        if set(answers) != set(payload["questions"]):
            raise ValueError("响应问题集合与请求不一致")
        items = list(answers.items())
    out = []
    for qid, ans in items:
        if not isinstance(ans, dict):
            raise ValueError(f"问题 {qid} 的答案不是对象")
        kind = ans.get("type")
        if kind not in {"noul", "predicate", "choice", "score", "refusal", "box"}:
            raise ValueError(f"未识别的答案类型 {kind!r}；保留原始响应排查")
        value = (ans.get("noul") if kind == "noul" else
                 ans.get("probability") if kind == "predicate" else
                 ans.get("choice") if kind == "choice" else
                 ans.get("score") if kind == "score" else
                 ans.get("box") if kind == "box" else None)
        out.append({"question_id": qid, "provider": provider, "type": kind,
                    "value": value, "vendor_confidence": ans.get("confidence"),
                    "raw_answer": ans})
    return out

def call(provider: str, args: argparse.Namespace) -> bool:
    url = endpoint_for(provider, args.execute)
    payload = load_payload(provider, args.request, args.model, args.execute)
    headers = headers_for(provider, args.execute)
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    fingerprint = hashlib.sha256(data).hexdigest()
    if not args.execute:
        print(json.dumps({"provider": provider, "mode": "dry-run", "url": url,
                          "headers": headers, "request_sha256": fingerprint,
                          "body": payload}, ensure_ascii=False, indent=2))
        return True
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    folder = args.output / f"{stamp}-{provider}"
    folder.mkdir(parents=True, exist_ok=False)
    # 示例业务数据可公开；改成真实工单时，应先脱敏并配置安全的日志目录。
    (folder / "request.json").write_bytes(data)
    req = Request(url, data=data, headers=headers, method="POST")
    started = time.perf_counter()
    try:
        try:
            with build_opener(NoRedirect()).open(req, timeout=args.timeout) as r:
                status, response_headers, raw = r.status, r.headers, r.read()
        except HTTPError as e:
            status, response_headers, raw = e.code, e.headers, e.read()
    except (URLError, TimeoutError, OSError) as exc:
        meta = {"provider": provider, "url": url, "request_sha256": fingerprint,
                "network_error": str(exc), "elapsed_seconds": time.perf_counter()-started}
        (folder / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
        print(f"{provider}: 网络失败；请求是否已被服务端处理未知。日志：{folder}", file=sys.stderr)
        return False
    meta = {"provider": provider, "url": url, "status": status,
            "requested_model": payload.get("model"), "request_sha256": fingerprint,
            "elapsed_seconds": time.perf_counter()-started,
            "response_headers": {k.lower(): v for k, v in response_headers.items()
                                 if k.lower() in SAFE_HEADERS}}
    (folder / "response.body").write_bytes(raw)
    try:
        parsed = json.loads(raw)
    except (ValueError, UnicodeError):
        parsed = None  # 504 可为 HTML，404/405 可为空，不能无条件 JSON decode。
    if isinstance(parsed, dict):
        meta["returned_model"] = parsed.get("model")
        meta["usage"] = parsed.get("usage")
    ok = 200 <= status < 300
    if ok:
        try:
            result = normalize(provider, payload, parsed)
            (folder / "normalized.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        except (ValueError, KeyError, TypeError) as exc:
            ok = False
            meta["contract_error"] = str(exc)
    (folder / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    print(f"{provider}: HTTP {status}; elapsed={meta['elapsed_seconds']:.3f}s; 日志：{folder}")
    return ok

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--provider", choices=(*PROVIDERS, "all"), required=True)
    ap.add_argument("--execute", action="store_true", help="实际请求 API 并可能产生费用；默认不联网")
    ap.add_argument("--request", type=Path, help="自定义请求 JSON；不可与 all 同用")
    ap.add_argument("--model", help="覆盖模型或微软 deployment；不可与 all 同用")
    ap.add_argument("--timeout", type=float, default=90)
    ap.add_argument("--output", type=Path, default=Path("runs"))
    args = ap.parse_args()
    if args.timeout <= 0:
        ap.error("timeout 必须大于 0")
    if args.provider == "all" and (args.request or args.model):
        ap.error("--request / --model 只用于单一 provider")
    success = True
    for provider in PROVIDERS if args.provider == "all" else (args.provider,):
        try:
            success = call(provider, args) and success
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            print(f"{provider}: {exc}", file=sys.stderr)
            success = False
    return 0 if success else 1

if __name__ == "__main__":
    raise SystemExit(main())
```

<span id="verification"></span>



## 接入检查与未知项

将公开事实、局部推导和待实测项变成可执行的工程清单。

| 测试点 | 构造方式 | 预期 / 注意事项 |
| --- | --- | --- |
| 顶层协议混用 | 把 input 发给 Pplx / 把 state 直接发给 OpenAI | Pplx 未知顶层字段应失败；OpenAI 按必填/字段契约处理。 |
| 省略 model | 四家分别删去 model | Jev / OpenAI / Pplx 已明确必填；微软按部署要求验证实际状态码。 |
| 空题集合 | {} 或 \[\] | Jev / Pplx ≥1；OpenAI 1–400；微软部署实测，不能伪造结论。 |
| 题量边界 | Pplx 128/129，OpenAI 400/401 | 验证错误状态和完整原始响应；不把边界测试混入准确率评测。 |
| 候选数量 | 1、2、255、256 个 choice | Jev / Pplx 1–255；OpenAI 2–255；微软上限待核验。 |
| 等级数量 | 1、2、10、11 个 score 等级 | Jev / Pplx 1–10；OpenAI 2–10；微软上限待核验。 |
| 空值区分 | 字段省略、显式 null、空字符串、空对象 | 分别测试；不能将 nullable 与 optional 混为一谈。 |
| Noul 无定义 | 仅传 type=noul | Pplx 明确 400；其他家依据各自证据，不套用同一预期。 |
| Score null 元素 | criteria 中插入 null | Jev / Pplx 不接受；不要用 choice 描述允许 null 推导 score 也允许。 |
| 类型保留 | OpenAI 同时提供 true 与 "true" | 验证适配器不合并成一个字符串 key。 |
| 名称缺失 | OpenAI 省略 name | 应按 index 关联；响应 name=null 不是丢题。 |
| 工具引用完整性 | 只有 function\_call\_output、call\_id 不匹配 | 在调用前本地拦截；测试服务端实际拒绝形状。 |
| 角色内容限制 | 给 developer 放 image / 给工具 output 放 input\_json | 不要误用 user 支持的全部 Content 类型。 |
| OpenAI 部分 refusal | 使用离线 fixture / 合规测试样本 | 拒答与 0 概率、false、空答案分开处理。 |
| 图片来源 | 同图 HTTP URL / data URL / raw base64 | OpenAI、Pplx、Jev 三种契约不同；微软不发送图片。 |
| Jev 图片开关 | 有 / 无实验 Header | 分别记录错误与成功；不能默默自动开启风险功能。 |
| Jev multipart 绑定 | part 缺失、重复、未使用、错误格式 | 验证媒介语义，不仅验证 JSON 语法。 |
| Pplx 主 / Flash 分组 | 相同 state 单题、多题和不同组合 | 记录答案漂移及 usage 差异；冻结分组后再调阈值。 |
| 缓存冷热 | OpenAI 同 prefix，首次/再次/更改断点 | 读取实际 cache\_write\_tokens / cached\_tokens，不凭延迟猜测。 |
| 模型别名 | 使用 latest 与明确版本 | 保存 requested / returned；Pplx 回显不能证明底层快照。 |
| 错误体异构 | mock 404 空体、504 HTML、429 JSON | 先按 HTTP status 处理，不让 JSONDecodeError 掩盖原始错误。 |
| Score 数学一致性 | Σp≈1、score≈Σi·pᵢ、索引完整 | 按数值容差检查；不强制所有 provider confidence 公式一致。 |
| 执行安全 | 模型给高置信业务动作建议 | 仍经 Policy / 权限 / 人工门禁；拒绝自动升级模型权限。 |
| 回归可复现 | 保存问题标准、版本、组合、请求指纹 | 避免只留下最终分类标签而无法追查变化来源。 |

边界值来自前述官方约束；测试方法和验收策略为本文设计。[\[J1\]](#source-J1 "TypeSafe · System One API")[\[J2\]](#source-J2 "TypeSafe · 官方 OpenAPI")[\[J6\]](#source-J6 "TypeSafe · Images")[\[J9\]](#source-J9 "TypeSafe · Confidence")[\[O1\]](#source-O1 "OpenAI · Create a decision")[\[O2\]](#source-O2 "OpenAI · Decisions guide")[\[M1\]](#source-M1 "Microsoft Learn · Deploy and use Microsoft-Decision-1")[\[M2\]](#source-M2 "Microsoft Foundry · 模型卡")[\[P1\]](#source-P1 "Perplexity · Decisions quickstart")[\[P3\]](#source-P3 "Perplexity · 官方 OpenAPI")

### 尚未确认的规格

| 供应商 | 本次仍缺乏公开确认的内容 | 推荐处理 |
| --- | --- | --- |
| Microsoft | 完整 OpenAPI；所有 nested required / nullable；choice / score / questions 的硬上限；完整错误 JSON；confidence 公式 | 先采用指南中安全子集；用实际 deployment 留存响应与负例，或向 Azure 支持确认。 |
| OpenAI | 本次所读文档中没有与 Jev / Pplx 同样明确的 confidence 数学公式；同步端点整体 HTTP body / 总上下文上限不能从字段 maxLength 推断 | 不共享阈值；用当前模型/账户文档与实际返回确认限制。 |
| Jev | n=1 置信度边界没有在已读公式示例中处理；实验功能未来稳定性不作保证 | 业务上至少两个候选/等级；实验路径单独做契约回归。 |
| Perplexity | latest 回显无法得出真正不可变模型快照；本次没有真实账户的可用配额 / 账单 | 显式模型名 + 评测回归；真实响应和账单作为最后依据。 |
| 共同 | 本次没有已鉴权实测、延迟/吞吐测量、准确率/概率校准数据 | 示例是接入材料，不是 Benchmark 排名；不把模板数值用作选型结论。 |

**结论**

这四家形成的是相近的决策原语，而非一份完全相同的协议。Jev 提供紧凑的状态与媒体引用契约；OpenAI 更贴近 Agent 消息与治理体系；微软将决策挂接到企业部署资源；Perplexity 在相似 JSON 下具有独立的分组与概率语义。企业接入应统一业务问题和证据留存，不应强行统一没有等价关系的数值和能力。

<span id="sources"></span>



## 来源与示例下载

每一项规格都可以回到原始文档；本页无需联网即可阅读。

### 下载示例与附件

所有文件已嵌入本页。可以导出完整 ZIP，也可以单独获取脚本、请求、类型定义和测试图片。

附件导出需要启用 JavaScript；本页代码与字段表仍可直接阅读、选中复制。

原资料记录的来源访问日期为 **2026-10-26**。页面可能持续更新；本文的类型重写与中文解读不是任何供应商的官方文档副本。若文档与实际部署不同，应记录版本、原始请求和原始响应后核验，不以本文覆盖服务端事实。

<span id="source-J1"></span>



J1

### [TypeSafe · System One API](https://docs.typesafe.ai/api/system-one)

端点、Headers、请求和响应约束

https://docs.typesafe.ai/api/system-one

<span id="source-J2"></span>



J2

### [TypeSafe · 官方 OpenAPI](https://api.typesafe.ai/openapi.json)

完整 union、required / nullable、assets / box、错误 Schema

https://api.typesafe.ai/openapi.json

<span id="source-J3"></span>



J3

### [TypeSafe · Choice](https://docs.typesafe.ai/primitives/choice)

无序候选集、choice 输出

https://docs.typesafe.ai/primitives/choice

<span id="source-J4"></span>



J4

### [TypeSafe · Score](https://docs.typesafe.ai/primitives/score)

有序量表、期望分数与 legend

https://docs.typesafe.ai/primitives/score

<span id="source-J5"></span>



J5

### [TypeSafe · Noul](https://docs.typesafe.ai/primitives/noul)

二元概率的解释

https://docs.typesafe.ai/primitives/noul

<span id="source-J6"></span>



J6

### [TypeSafe · Images](https://docs.typesafe.ai/images)

占位引用、JSON / multipart、图片限制

https://docs.typesafe.ai/images

<span id="source-J7"></span>



J7

### [TypeSafe · Box](https://docs.typesafe.ai/primitives/box)

实验性定位类型及归一化坐标

https://docs.typesafe.ai/primitives/box

<span id="source-J8"></span>



J8

### [TypeSafe · Models](https://docs.typesafe.ai/models)

模型选择与上下文边界

https://docs.typesafe.ai/models

<span id="source-J9"></span>



J9

### [TypeSafe · Confidence](https://docs.typesafe.ai/confidence)

Choice / Score 置信度公式

https://docs.typesafe.ai/confidence

<span id="source-J10"></span>



J10

### [TypeSafe · Errors](https://docs.typesafe.ai/api/errors)

400 / 422 / 429 / 529 等错误

https://docs.typesafe.ai/api/errors

<span id="source-O1"></span>



O1

### [OpenAI · Create a decision](https://developers.openai.com/api/reference/resources/decisions/methods/create)

完整字段类型、八种 input item、响应与 usage

https://developers.openai.com/api/reference/resources/decisions/methods/create

<span id="source-O2"></span>



O2

### [OpenAI · Decisions guide](https://developers.openai.com/api/docs/guides/decisions)

调用范式、问题类型、限制与 refusal

https://developers.openai.com/api/docs/guides/decisions

<span id="source-O3"></span>



O3

### [OpenAI · Error codes](https://developers.openai.com/api/docs/guides/error-codes)

平台级 HTTP 错误和重试建议

https://developers.openai.com/api/docs/guides/error-codes

<span id="source-M1"></span>



M1

### [Microsoft Learn · Deploy and use Microsoft-Decision-1](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/how-to/use-foundry-models-microsoft-decision)

部署、鉴权、三个问题类型、调用及错误处理

https://learn.microsoft.com/en-us/azure/foundry/foundry-models/how-to/use-foundry-models-microsoft-decision

<span id="source-M2"></span>



M2

### [Microsoft Foundry · 模型卡](https://ai.azure.com/catalog/models/Microsoft-Decision-1)

32,768 上下文、仅文本、Preview 与能力边界

https://ai.azure.com/catalog/models/Microsoft-Decision-1

<span id="source-M3"></span>



M3

### [Microsoft Learn · Quotas and limits](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/quotas-limits)

按部署类型和层级划分的请求配额

https://learn.microsoft.com/en-us/azure/foundry/foundry-models/quotas-limits

<span id="source-M4"></span>



M4

### [Microsoft · 发布说明](https://commandline.microsoft.com/microsoft-decision-1-model-foundry/)

单次决策评分、产品定位

https://commandline.microsoft.com/microsoft-decision-1-model-foundry/

<span id="source-M5"></span>



M5

### [Microsoft Community Hub · Getting started](https://techcommunity.microsoft.com/blog/educatordeveloperblog/not-every-decision-needs-an-llm-getting-started-with-microsoft-decision-1/4563468)

官方站点检索摘要补充 confidence / legend；本次未取回完整正文，证据强度低于正式 Reference

https://techcommunity.microsoft.com/blog/educatordeveloperblog/not-every-decision-needs-an-llm-getting-started-with-microsoft-decision-1/4563468

<span id="source-P1"></span>



P1

### [Perplexity · Decisions quickstart](https://docs.perplexity.ai/docs/decisions/quickstart)

图像、模型、分组、计费、限流和非 JSON 错误

https://docs.perplexity.ai/docs/decisions/quickstart

<span id="source-P2"></span>



P2

### [Perplexity · Decisions API reference](https://docs.perplexity.ai/api-reference/decisions-post)

端点、调用示例及结构

https://docs.perplexity.ai/api-reference/decisions-post

<span id="source-P3"></span>



P3

### [Perplexity · 官方 OpenAPI](https://docs.perplexity.ai/openapi.json)

DecisionsRequest/Response、问题与答案类型、错误及公式

https://docs.perplexity.ai/openapi.json

### 示例附件

- [README.md](/downloads/README.md)
- [common.ts](/downloads/common.ts)
- [decision_compare.py](/downloads/decision_compare.py)
- [fixture.png](/downloads/fixture.png)
- [jev-request.ts](/downloads/jev-request.ts)
- [jev-response.ts](/downloads/jev-response.ts)
- [jev.curl.sh](/downloads/jev.curl.sh)
- [jev.image.request.json](/downloads/jev.image.request.json)
- [jev.multipart.request.json](/downloads/jev.multipart.request.json)
- [jev.request.json](/downloads/jev.request.json)
- [jev.response.illustrative.json](/downloads/jev.response.illustrative.json)
- [make_image_requests.py](/downloads/make_image_requests.py)
- [microsoft-request.ts](/downloads/microsoft-request.ts)
- [microsoft-response.ts](/downloads/microsoft-response.ts)
- [microsoft.curl.sh](/downloads/microsoft.curl.sh)
- [microsoft.request.json](/downloads/microsoft.request.json)
- [microsoft.response.illustrative.json](/downloads/microsoft.response.illustrative.json)
- [openai-request.ts](/downloads/openai-request.ts)
- [openai-response.ts](/downloads/openai-response.ts)
- [openai.curl.sh](/downloads/openai.curl.sh)
- [openai.image.request.json](/downloads/openai.image.request.json)
- [openai.request.json](/downloads/openai.request.json)
- [openai.response.illustrative.json](/downloads/openai.response.illustrative.json)
- [openai.tools.request.json](/downloads/openai.tools.request.json)
- [perplexity-request.ts](/downloads/perplexity-request.ts)
- [perplexity-response.ts](/downloads/perplexity-response.ts)
- [perplexity.curl.sh](/downloads/perplexity.curl.sh)
- [perplexity.image.request.json](/downloads/perplexity.image.request.json)
- [perplexity.request.json](/downloads/perplexity.request.json)
- [perplexity.response.illustrative.json](/downloads/perplexity.response.illustrative.json)
- [test_examples.py](/downloads/test_examples.py)
- [decision_api_examples.zip](/downloads/decision_api_examples.zip)
