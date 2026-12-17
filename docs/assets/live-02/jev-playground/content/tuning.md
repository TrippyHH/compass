<span id="method"></span>



<span id="method-title"></span>

## 先定义，再运行，再学习

三个层次对应三类可修改的对象：请求、流程、学习产物。排查时从当前错误所在层开始。

这是一条投入顺序，也是一张排错地图。线上误判可回到第 1 阶段改判据；累计的失败样本进入第 3 阶段，再用评测约束下一轮修改。三阶段归类属于课程方法整理。

<span id="api"></span>



<span id="api-title"></span>

## 代码中的 Jev 调用约定

全部示例采用 `POST https://api.typesafe.ai/v1/systemone`：`state` 放材料，`questions` 放判断要求。Noul 用于是非判断，Choice 用于互斥选项；有序等级评分可用 Score。本页封装只实现用到的前两种题型。[接口规范](https://docs.typesafe.ai/api/system-one)

**Noul → p(是)**

`answers[id].noul` 接近 0 支持“否”，接近 1 支持“是”。

**Choice → 选项与分布**

`choice` 是选项 ID；`confidence` 描述分布集中程度，不等同业务正确率。

**应用 → 动作**

`review`、阈值、缓存、升级都由下方应用代码实现，均非 Jev 请求参数。

先复制下面的公共封装，再复制所需小节的两段代码到同一个 `.ts` 文件。示例函数接收 `ask`；服务端用密钥与固定模型 ID 调用 `createAsk(apiKey, model)` 创建它。使用支持 fetch 的 Node.js 运行环境，密钥不放网页。封装遇到超时、HTTP 或响应格式错误会抛出异常，调用方应转复核，不能默认通过。

展开公共 TypeScript 封装：真实 HTTP 请求、响应校验与辅助函数

公共封装 · 其他小节共用 TypeScript

```typescript
export type Json = string | number | boolean | null |
  Json[] | { [key: string]: Json };
export type Question =
  | { type: "noul"; instructions: string }
  | { type: "choice"; instructions: string;
      criteria: Record<string, string> };
export type Answer =
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string;
      probabilities: Record<string, number>; confidence: number };
export type Answers = Record<string, Answer>;
export type Ask = (state: Json,
  questions: Record<string, Question>) => Promise<Answers>;

export const noul = (instructions: string): Question =>
  ({ type: "noul", instructions });
export const choice = (instructions: string,
  criteria: Record<string, string>): Question =>
  ({ type: "choice", instructions, criteria });

export function probability(a: Answers, id: string): number {
  const value = a[id];
  if (!value || value.type !== "noul") throw Error("Expected Noul: " + id);
  return value.noul;
}
export function selected(a: Answers, id: string): string {
  const value = a[id];
  if (!value || value.type !== "choice") throw Error("Expected Choice: " + id);
  return value.choice;
}

function object(x: unknown): x is Record<string, unknown> {
  return typeof x === "object" && x !== null && !Array.isArray(x);
}
function unit(x: unknown): x is number {
  return typeof x === "number" && Number.isFinite(x) && x >= 0 && x <= 1;
}

// 只实现本页用到的 Noul / Choice。失败抛出，由调用方转复核。
export function createAsk(apiKey: string, model: string): Ask {
  if (!apiKey || !model) throw Error("Missing API key or pinned model");
  return async (state, questions) => {
    const response = await fetch("https://api.typesafe.ai/v1/systemone", {
      method: "POST",
      headers: { Authorization: "Bearer " + apiKey,
        "Content-Type": "application/json" },
      body: JSON.stringify({ model, state, questions }),
      signal: AbortSignal.timeout(10_000)
    });
    if (!response.ok) throw Error("Jev HTTP " + response.status);
    const body: unknown = await response.json();
    if (!object(body) || !object(body.answers)) throw Error("Invalid response");
    const answers: Answers = {};
    for (const [id, q] of Object.entries(questions)) {
      const a = body.answers[id];
      if (!object(a) || a.type !== q.type) throw Error("Invalid answer: " + id);
      if (q.type === "noul" && a.type === "noul" && unit(a.noul)) {
        answers[id] = { type: "noul", noul: a.noul };
      } else if (q.type === "choice" && a.type === "choice" &&
                 typeof a.choice === "string" &&
                 Object.hasOwn(q.criteria, a.choice) &&
                 unit(a.confidence) && object(a.probabilities)) {
        const probs: Record<string, number> = {};
        for (const key of Object.keys(q.criteria)) {
          const value = a.probabilities[key];
          if (!unit(value)) throw Error("Missing probability: " + key);
          probs[key] = value;
        }
        const sum = Object.values(probs).reduce((s, p) => s + p, 0);
        if (Math.abs(sum - 1) > 0.02) throw Error("Invalid probability sum");
        answers[id] = { type: "choice", choice: a.choice,
          probabilities: probs, confidence: a.confidence };
      } else { throw Error("Invalid answer fields: " + id); }
    }
    return answers;
  };
}
```

代码已通过 TypeScript 严格类型检查与本地替身测试，未持密钥执行 Jev 调用。场景、阈值、标签与演算数据均为教学构造，不能据此推断模型实效。完整代码顺序为公共封装 → 各节 Bad case → Good case；不同小节使用独立函数名。

<span id="define"></span>



<span id="stage-1"></span>

## 把判断题定义清楚

人工能按同一判据标注；关键证据可见；正确答案能进入候选集。

<span id="rubric"></span>



01

明确判据与拆分维度

<span id="title-rubric"></span>

### 把“感觉不错”改成一张验收单

[回目录 ↑](#method)

应用场景

周报发送前质检。文笔流畅，但报告把“收入上涨”解释为活动效果；现有数据只包含同期变化，没有因果证据。

#### Bad case 问题在哪里

“这份报告好吗”混合了数据、推论和表达。一个总分无法告诉程序应当修哪里，漂亮的文笔也可能掩盖事实问题。

原做法 · 明确判据与拆分维度 TypeScript

```typescript
export type Report = {
  text: string;
  reportedRevenueCents: number;
  ledgerRevenueCents: number;
  evidence: string[];
};

export async function bad01(ask: Ask, report: Report) {
  const a = await ask(report, {
    good: noul("这是一份高质量、可以发送的周报吗？")
  });
  return probability(a, "good") > 0.8 ? "send" : "review";
}
```

#### Good case 改动的主逻辑

先由代码核对金额，再分别检查“结论有依据”和“因果表述克制”。硬条件使用 AND；用于排序的软评分才考虑加权。

修改后 · 明确判据与拆分维度 TypeScript

```typescript
export async function good01(ask: Ask, report: Report) {
  // 金额来自账本；确定性检查无需交给模型。
  if (report.reportedRevenueCents !== report.ledgerRevenueCents) {
    return { action: "fix", reasons: ["金额与账本不符"] };
  }
  const a = await ask(report, {
    supported: noul("报告中的业务结论是否都能从 evidence 得到支持？"),
    causal: noul("仅有同期变化时，报告是否避免断言因果关系？")
  });
  const reasons: string[] = [];
  if (probability(a, "supported") < 0.9) reasons.push("补结论依据");
  if (probability(a, "causal") < 0.9) reasons.push("修改因果表述");
  return { action: reasons.length ? "review" : "send", reasons };
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>账本金额一致</li><li>有依据 0.96；因果克制 0.18</li><li>review：修改因果表述</li></ol></figure>

#### 理解这处改动

两个概率属于两道题，不能相乘后声称“报告正确率”。阈值 0.9 只是演示参数，选择方法见第 05 节。

#### 怎样验证

分别统计数据错误漏放、无依据结论漏放、人工复核量，保留每个失败原因。

相关依据：[Composite scoring](https://docs.typesafe.ai/patterns/composite-scoring)。场景、代码与调优路径为课程改编。

<span id="state"></span>



02

状态表示与证据组织

<span id="title-state"></span>

### 给判断者一份完整案卷

[回目录 ↑](#method)

应用场景

用户要求“比较华东三个渠道的退货率”。系统已有订单表，但用户没有明确按下单月还是退款月统计。

#### Bad case 问题在哪里

把整个聊天记录塞进 state，再问“能执行吗”，会把关键缺口埋在背景里。模型也无法替业务决定默认统计口径。

原做法 · 状态表示与证据组织 TypeScript

```typescript
export async function bad02(ask: Ask, chat: string) {
  const a = await ask(chat, {
    ready: noul("信息够不够？可以直接开始数据分析吗？")
  });
  return probability(a, "ready") > 0.8 ? "query" : "clarify";
}
```

#### Good case 改动的主逻辑

把问题、已确认口径、缺失字段分开表示。能确定的缺失先用代码拦住；字段齐全后，再检查取数计划与用户意图是否一致。

修改后 · 状态表示与证据组织 TypeScript

```typescript
export type AnalysisBrief = {
  request: string;
  metric: string | null;
  period: string | null;
  timeBasis: string | null;
  region: string;
  channels: string[];
  queryPlan: string;
};

export async function good02(ask: Ask, brief: AnalysisBrief) {
  const required = ["metric", "period", "timeBasis"] as const;
  const missing = required.filter(key => !brief[key]?.trim());
  if (missing.length) return { action: "clarify", missing };

  const a = await ask({ task: brief, status: "口径已由用户确认" }, {
    aligned: noul("queryPlan 是否遵循用户请求及所有已确认口径？")
  });
  return { action: probability(a, "aligned") >= 0.9
    ? "query" : "revise_plan", missing: [] };
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>period＝2026-09；timeBasis＝null</li><li>本地检查发现口径缺失</li><li>clarify：按下单月还是退款月？</li></ol></figure>

#### 理解这处改动

缺失事实需要补充。给更长的上下文或更强的模型，都不能替代用户尚未做出的业务选择。

#### 怎样验证

用“只有一个关键字段缺失”的样本测试；同时核对压缩 state 后该字段是否仍可见。

相关依据：[State](https://docs.typesafe.ai/concepts/state)。场景、代码与调优路径为课程改编。

<span id="candidates"></span>



03

候选空间与绝对适配

<span id="title-candidates"></span>

### 先缩小菜单，再允许“都不合适”

[回目录 ↑](#method)

应用场景

Agent 需要为“修改现有 PPT 的配色”选择技能。检索返回了写作、新建幻灯片、编辑幻灯片等候选。

#### Bad case 问题在哪里

给出一堆技能名并强制选一个，模型只能在当前菜单中找相对最像的。即使所有技能都不适用，也会选出第一名。

原做法 · 候选空间与绝对适配 TypeScript

```typescript
export type Skill = {
  id: string; description: string; fullInstructions: string;
  enabled: boolean; retrievalScore: number;
};

export async function bad03(ask: Ask, request: string, skills: Skill[]) {
  const criteria = Object.fromEntries(skills.map(s => [s.id, s.id]));
  const a = await ask(request, {
    skill: choice("必须选出最合适的技能", criteria)
  });
  return selected(a, "skill");
}
```

#### Good case 改动的主逻辑

只保留可用技能，读取检索前列候选的完整说明；再单独判断是否适配，并为缺信息和无匹配保留出口。

修改后 · 候选空间与绝对适配 TypeScript

```typescript
export async function good03(ask: Ask, request: string, skills: Skill[]) {
  // retrievalScore 由上游检索产生；预留项不能与技能 ID 重名。
  const shortlist = skills.filter(s => s.enabled)
    .sort((a, b) => b.retrievalScore - a.retrievalScore).slice(0, 3);
  if (!shortlist.length) return "no_match";
  const reserved = ["no_match", "need_more_information"];
  if (shortlist.some(s => reserved.includes(s.id))) throw Error("Reserved ID");
  const criteria = Object.fromEntries(shortlist.map(s =>
    [s.id, s.description + "\n" + s.fullInstructions]));
  criteria.no_match = "所有候选均无法完成任务";
  criteria.need_more_information = "缺少区分候选所必需的信息";
  const a = await ask({ request }, {
    skill: choice("选择能够完成用户任务的技能，允许拒选。", criteria)
  });
  const id = selected(a, "skill");
  if (reserved.includes(id)) return id;
  const skill = shortlist.find(s => s.id === id)!;
  // 第二次请求：对已选技能做绝对适配检查。
  const fit = await ask({ request, instructions: skill.fullInstructions }, {
    fits: noul("仅使用该技能，能否完成用户请求的操作？")
  });
  return probability(fit, "fits") >= 0.9 ? id : "no_match";
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>Top 3：写文案 / 新建 PPT / 改 PPT</li><li>Choice 选“改 PPT” → Noul 复查</li><li>通过才加载；全部不适配则 no_match</li></ol></figure>

#### 理解这处改动

Top 3 是示例预算。先量“正确技能进入 shortlist 的比例”；没有进入候选集的正确答案，精判阶段找不回来。

#### 怎样验证

分别测候选召回、正确加载、无匹配时误加载。Choice 的赢家概率不能当作技能执行成功率。

相关依据：[Skill suggestion](https://docs.typesafe.ai/cookbooks/skill_suggestion)。场景、代码与调优路径为课程改编。

<span id="examples"></span>



04

业务示例与难负例

<span id="title-examples"></span>

### 用最容易混淆的反例画边界

[回目录 ↑](#method)

应用场景

BI 助手把“预测模块是什么意思？”错误地送入销量预测流程。句中有“预测”，用户却在问概念。

#### Bad case 问题在哪里

只提供“预测下月销量”这样的标准正例，无法解释“提到预测”与“要求预测”之间的差异。

原做法 · 业务示例与难负例 TypeScript

```typescript
export const intentQuestion = choice("按用户真正要完成的任务分类。", {
  forecast: "估计未来实际会发生的业务数值",
  explain_past: "解释过去结果为何发生",
  scenario: "在用户假设成立时计算结果",
  concept: "解释词语、指标或功能概念"
});

export async function bad04(ask: Ask, text: string) {
  return selected(await ask({ text, examples: [
    { text: "预测下月销量", label: "forecast" }
  ] }, { intent: intentQuestion }), "intent");
}
```

#### Good case 改动的主逻辑

保留同一套类别定义，补充会被关键词诱导的难负例。示例说明标签对应的意图，并把当前待分类文本单独放置。

修改后 · 业务示例与难负例 TypeScript

```typescript
export async function good04(ask: Ask, text: string) {
  const state = {
    currentRequest: text,
    labeledExamples: [
      { text: "预测下月销量", label: "forecast",
        reason: "要求估计未来值" },
      { text: "预测模块是什么意思？", label: "concept",
        reason: "解释功能，没有要求计算未来值" },
      { text: "假如下月价格降 5%，销量会怎样？", label: "scenario",
        reason: "前提是用户给定的假设" },
      { text: "上月预测为什么不准？", label: "explain_past",
        reason: "复盘已经发生的误差" }
    ]
  };
  return selected(await ask(state, {
    intent: { ...intentQuestion,
      instructions: "参考已标注边界，仅分类 currentRequest 的真实意图。" }
  }), "intent");
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>输入：预测模块是什么意思？</li><li>看请求动作“解释”，忽略关键词诱导</li><li>目标标签：concept</li></ol></figure>

#### 理解这处改动

这是期望行为，是否改善要实测。示例从开发集选取；把测试集难例抄进示例后，原测试集就失去独立性。

#### 怎样验证

固定模型、判据和测试集，只比较“无示例 / 正例 / 正例＋难负例”；观察改善是否伴随其他类别退化。

相关依据：[State](https://docs.typesafe.ai/concepts/state)。场景、代码与调优路径为课程改编。

<span id="operate"></span>



<span id="stage-2"></span>

## 把答案接进业务流程

按错误类型核算代价；升级有针对性；扰动与缓存不会悄悄改变行为。

<span id="thresholds"></span>



05

概率校准、阈值与覆盖率

<span id="title-thresholds"></span>

### 为不同错误标价，再决定交给谁

[回目录 ↑](#method)

应用场景

客服工单需要判断“客户是否明确要求退款”。误进退款流程的代价较高；不确定的工单交给人工确认。此处只做意图分流，不直接执行退款。

#### Bad case 问题在哪里

把 Noul 值当 confidence，再统一用 0.8 切分，会把“明确为否”也当成不确定，并隐藏错误类型与人工成本。

原做法 · 概率校准、阈值与覆盖率 TypeScript

```typescript
export function bad05(p: number) {
  // p = 0.02 很支持“否”，这里却把它送去复核。
  return p > 0.8 ? "refund_flow" : "review";
}
```

#### Good case 改动的主逻辑

先明确 p 表示“要求退款”的概率。用已标注验证样本，枚举“不退款 / 复核 / 退款流程”的两个门槛，比较总代价和自动覆盖率。

修改后 · 概率校准、阈值与覆盖率 TypeScript

```typescript
export type LabeledProbability = { p: number; yes: boolean };
export type Band = { low: number; high: number };
export function route05(p: number, band: Band) {
  if (p >= band.high) return "refund_flow";
  if (p <= band.low) return "other_flow";
  return "review";
}

export function good05(validation: LabeledProbability[]) {
  if (!validation.length) throw Error("Empty validation set");
  const trials = [];
  for (const low of [0.1, 0.3, 0.5]) {
    for (const high of [0.6, 0.8, 0.9]) {
      let cost = 0, automatic = 0;
      for (const row of validation) {
        const action = route05(row.p, { low, high });
        if (action === "review") { cost += 1; continue; }
        automatic++;
        if (action === "refund_flow" && !row.yes) cost += 20;
        if (action === "other_flow" && row.yes) cost += 2;
      }
      trials.push({ low, high, cost,
        coverage: automatic / validation.length });
    }
  }
  return trials.sort((a, b) => a.cost - b.cost || b.coverage - a.coverage)[0]!;
}

export async function refundProbability(ask: Ask, message: string) {
  const a = await ask({ message }, {
    requested: noul("客户是否明确要求退回已支付的款项？仅咨询政策不算。")
  });
  return probability(a, "requested");
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>p＝0.02：强烈支持“未要求退款”</li><li>low＝0.1；high＝0.8（演示）</li><li>other_flow；中间区间才复核</li></ol></figure>

人工构造的验证集演算：p＝0.10 / 0.20 / 0.70 / 0.85 / 0.95，真值＝否 / 是 / 否 / 是 / 是。误进流程 20，漏进 2，复核 1；单位为相对代价。
| 低 / 高门槛 | 总代价 | 自动覆盖率 | 主要代价来自哪里 |
| --- | --- | --- | --- |
| 0.1 / 0.6 | 21 | 80% | 一次误进流程＋一次复核 |
| 0.1 / 0.8 | 2 | 60% | 两次复核 |
| 0.3 / 0.8 | 3 | 80% | 一次漏进流程＋一次复核 |

#### 理解这处改动

校准回答“报 0.8 的一组样本，实际有多大比例为真”；阈值回答“多大把握才自动处理”；覆盖率回答“多少样本进入自动流程”。三者分别记录。

#### 怎样验证

这里只演示基于验证集的经验代价选阈值，未实现概率校准器。换模型、判据或候选配置后重新验证；最终效果只在独立测试集上报告。

相关依据：[Confidence](https://docs.typesafe.ai/confidence)。场景、代码与调优路径为课程改编。

<span id="cascade"></span>



06

验证与有针对性的级联

<span id="title-cascade"></span>

### 先诊断卡在哪里，再选补救动作

[回目录 ↑](#method)

应用场景

小模型从采购确认单中抽取“预计交货日”。有的页面缺少交货条款，有的页面同时列出下单日与交货日，模型读错了字段。

#### Bad case 问题在哪里

只要有疑问就把相同材料转给更强模型，会在缺资料时重复猜测；即使重新抽取，也需要再次验收。

原做法 · 验证与有针对性的级联 TypeScript

```typescript
export type DeliveryInput = { source: string; date: string | null };
export type ExtractDelivery = (source: string) => Promise<string | null>;

export async function bad06(ask: Ask, input: DeliveryInput,
  strongerExtract: ExtractDelivery) {
  const a = await ask(input, { valid: noul("交货日是否正确？") });
  if (probability(a, "valid") > 0.8) return input.date;
  // 无论缺资料还是读错日期，都升级；升级结果直接采纳。
  return strongerExtract(input.source);
}
```

#### Good case 改动的主逻辑

资料缺失就补资料；资料存在但抽取不被支持，才升级抽取器；升级后的值仍回到同一个验收函数。

修改后 · 验证与有针对性的级联 TypeScript

```typescript
export async function good06(ask: Ask, input: DeliveryInput,
  strongerExtract: ExtractDelivery) {
  const a = await ask(input, {
    present: noul("source 是否明确写出预计交货日期？下单日不算。"),
    supported: noul("date 是否就是 source 明确写出的预计交货日期？")
  });
  if (probability(a, "present") < 0.9) {
    return { action: "request_delivery_clause", date: null };
  }
  if (input.date && probability(a, "supported") >= 0.9) {
    return { action: "accept", date: input.date };
  }
  const repaired = await strongerExtract(input.source);
  if (!repaired) return { action: "review", date: null };
  const verified = await ask({ source: input.source, date: repaired }, {
    supported: noul("date 是否就是 source 明确写出的预计交货日期？")
  });
  return probability(verified, "supported") >= 0.9
    ? { action: "accept", date: repaired }
    : { action: "review", date: null };
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>仅有下单日，未见交货日期</li><li>present 未通过</li><li>索取交货条款；不重复抽取</li></ol></figure>

#### 理解这处改动

strongerExtract 是应用传入的真实抽取服务函数，签名已给出；本例只展开 Jev 验证与升级控制。格式、日历合法性和写库仍由后续业务校验承担。

#### 怎样验证

记录升级率、升级后修复率、验收漏放率、端到端成本；缺资料分支应当零次调用升级模型。

相关依据：[SDE cascade](https://docs.typesafe.ai/cookbooks/sde_cascade)。场景、代码与调优路径为课程改编。

<span id="robustness"></span>



07

扰动与鲁棒性

<span id="title-robustness"></span>

### 题意不变，换一种摆法再考一次

[回目录 ↑](#method)

应用场景

Agent 为“修改既有 PPT”选择 author 或 editor。第一次返回 editor，看起来正确；调换候选顺序后却返回 author。

#### Bad case 问题在哪里

只跑一个顺序、只看输出是否合法，会漏掉位置偏好。把合法标签映射回数组下标，还可能让同一个数字指向不同动作。

原做法 · 扰动与鲁棒性 TypeScript

```typescript
export const editingChoices: Record<string, string> = {
  author: "从头创建新的 PPT",
  editor: "修改用户提供的既有 PPT"
};

export async function bad07(ask: Ask, request: string) {
  const a = await ask(request, {
    skill: choice("选择技能", editingChoices)
  });
  return { passed: Object.hasOwn(editingChoices, selected(a, "skill")) };
}
```

#### Good case 改动的主逻辑

使用稳定业务 ID。对保持任务含义不变的输入做变形测试，报告是否一致以及是否命中人工真值。

修改后 · 扰动与鲁棒性 TypeScript

```typescript
export async function good07(ask: Ask) {
  const request = "修改我上传的现有 PPT 的配色，保留原内容。";
  const reversed = Object.fromEntries(Object.entries(editingChoices).reverse());
  const variants: { name: string; state: Json;
    criteria: Record<string, string> }[] = [
    { name: "原顺序", state: { request }, criteria: editingChoices },
    { name: "反顺序", state: { request }, criteria: reversed },
    { name: "无关背景", state: { request, background: "今天办公室很安静。" },
      criteria: editingChoices }
  ];
  const results = [];
  for (const v of variants) {
    const a = await ask(v.state, { skill: choice("按请求选择技能", v.criteria) });
    results.push({ variant: v.name, choice: selected(a, "skill") });
  }
  return {
    results,
    consistent: new Set(results.map(r => r.choice)).size === 1,
    correct: results.every(r => r.choice === "editor")
  };
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>原顺序 → editor</li><li>反顺序 → author</li><li>consistent＝false；回到候选定义排查</li></ol></figure>

#### 理解这处改动

一致也可能一致地错。删除关键证据会改变题目，不能继续要求原答案；这种测试应当期待“澄清 / 不匹配”。执行时还要重查权限和资源版本，离线稳定性无法替代执行前校验。

#### 怎样验证

对同一变体重复运行，区分随机波动和顺序效应。修订判据或 state 后，用整套变体复测，保留最差分组结果。

相关依据：[Skill suggestion](https://docs.typesafe.ai/cookbooks/skill_suggestion)。场景、代码与调优路径为课程改编。

<span id="efficiency"></span>



08

合批、缓存与并发

<span id="title-efficiency"></span>

### 同一份材料一次读完，旧答案先验明身份

[回目录 ↑](#method)

应用场景

产品说明书发布前，检查过度承诺、规格缺失和保修说明。三道题共享同一文档；下一轮用户可能更新文档或权限。

#### Bad case 问题在哪里

串行发送相同长文会重复传输状态；结果缓存只用“文档 ID”作键，文档、判据或租户变化后仍可能命中旧答案。

原做法 · 合批、缓存与并发 TypeScript

```typescript
export const documentQuestions: Record<string, Question> = {
  promise: noul("文档是否含有缺乏依据的保证性承诺？"),
  missing: noul("文档是否缺少产品规格说明？"),
  warranty: noul("文档是否缺少保修范围说明？")
};

export async function bad08(ask: Ask, documentId: string, text: string,
  cache: Map<string, Answers>) {
  const hit = cache.get(documentId);
  if (hit) return hit;
  const answers: Answers = {};
  for (const [id, q] of Object.entries(documentQuestions)) {
    Object.assign(answers, await ask({ text }, { [id]: q }));
  }
  cache.set(documentId, answers);
  return answers;
}
```

#### Good case 改动的主逻辑

同一 state 上互不依赖的问题合成一次请求。结果缓存绑定租户、权限、输入、模型与策略版本；批量文档另设有限并发。

修改后 · 合批、缓存与并发 TypeScript

```typescript
export type ReviewContext = {
  tenantId: string; permissionsVersion: string;
  documentId: string; documentVersion: string; text: string;
};
// client.model 必须与 createAsk 的 model 相同。
export async function good08(client: { model: string; ask: Ask },
  c: ReviewContext, cache: Map<string, Answers>) {
  const state = { documentId: c.documentId, text: c.text };
  const questions = documentQuestions;
  // 教学版使用完整序列化键；生产可做摘要并配置 TTL / 容量。
  const key = JSON.stringify({
    tenant: c.tenantId, permissions: c.permissionsVersion,
    documentVersion: c.documentVersion,
    model: client.model, policy: "document-review-v1", state, questions
  });
  const hit = cache.get(key);
  if (hit) return hit;
  const answers = await client.ask(state, questions);
  cache.set(key, answers); // 失败抛出时不写缓存。
  return answers;
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>一份文档＋三道独立题</li><li>一次请求；完整身份命中才复用</li><li>文档或权限变化 → 重新判断</li></ol></figure>

#### 理解这处改动

问题 B 若需要问题 A 的答案，就应分两次调用。结果缓存与厂商前缀缓存不同；前缀缓存重用计算，结果缓存直接重用旧判断。本例 Map 为单进程教学实现，不含持久化与并发去重。

#### 怎样验证

先核对答案一致性，再测每文档总费用和 p95。并发逐级提高，遇到限流观察吞吐与尾延迟；不要把“全部 Promise.all”当成默认策略。

相关依据：[Parallel questions](https://docs.typesafe.ai/cookbooks/parallel_questions)。场景、代码与调优路径为课程改编。

<span id="learn"></span>



<span id="stage-3"></span>

## 用业务数据持续改进

开发与测试分开；数据和模型可追溯；收益足以承担训练与维护成本。

<span id="evaluation"></span>



09

评测驱动问题与特征优化

<span id="title-evaluation"></span>

### 用错题改判据，把考试卷留到最后

[回目录 ↑](#method)

应用场景

客服意图分类中，“先问一下退货条件”经常被当作退款申请。团队提出三版判据，希望自动选出较好的版本。

#### Bad case 问题在哪里

每改一版就看测试集成绩，再挑测试集上的冠军，等于把考试题用于训练；最终成绩会偏乐观。

原做法 · 评测驱动问题与特征优化 TypeScript

```typescript
export type IntentRow = {
  id: string; group: string; text: string; refund: boolean;
};
export async function accuracy09(ask: Ask, rubric: string, rows: IntentRow[]) {
  if (!rows.length) throw Error("Empty evaluation set");
  let correct = 0;
  for (const row of rows) {
    const a = await ask({ message: row.text }, { refund: noul(rubric) });
    if ((probability(a, "refund") >= 0.5) === row.refund) correct++;
  }
  return correct / rows.length;
}

export async function bad09(ask: Ask, candidates: string[], test: IntentRow[]) {
  const scores = [];
  for (const rubric of candidates) {
    scores.push({ rubric, accuracy: await accuracy09(ask, rubric, test) });
  }
  return scores.sort((a, b) => b.accuracy - a.accuracy)[0];
}
```

#### Good case 改动的主逻辑

开发集用于发现错误和改写候选判据，验证集用于选版本。锁定模型与判据后，只做一次独立测试；测试失败也不回头按该测试集挑版本。

修改后 · 评测驱动问题与特征优化 TypeScript

```typescript
export async function good09(ask: Ask, candidatesFromDev: string[],
  validation: IntentRow[], sealedTest: IntentRow[]) {
  if (!candidatesFromDev.length) throw Error("No candidate rubrics");
  const groups = new Set(validation.map(r => r.group));
  if (sealedTest.some(r => groups.has(r.group))) throw Error("Group leakage");
  let winner = candidatesFromDev[0]!;
  let best = -1;
  for (const rubric of candidatesFromDev) {
    const score = await accuracy09(ask, rubric, validation);
    if (score > best) { best = score; winner = rubric; }
  }
  // 先锁定 winner，再读取测试结果；此后不再选版本。
  const testAccuracy = await accuracy09(ask, winner, sealedTest);
  return { rubric: winner, validationAccuracy: best, testAccuracy };
}

export const candidateRubrics = [
  "用户在谈退款吗？",
  "用户是否要求退款？",
  "用户是否明确要求退回已付款项？询问规则、假设和转述不算。"
];
// 候选由开发集错题提出；本函数只负责验证集选型与最终测量。
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>开发集：发现“咨询规则”误判</li><li>验证集：比较三版判据，锁定一版</li><li>独立测试：只评价锁定版本</li></ol></figure>

#### 这一类还包括“把答案变成特征”

例如把“是否明确申请退款”“是否只问政策”“是否缺少订单号”的 Noul 值组成数值向量，再训练一个业务分类器。分类器从人工标签学习组合权重，Jev 权重保持不变。TypeSafe 的 feature discovery 示例展示了这条路线；本节代码聚焦更容易复用的判据选型循环。

#### 理解这处改动

代码用准确率演示数据流；类别不均衡或错误代价不同时，换成分组召回与业务损失。自动提议新判据的 LLM 也只能看到开发数据和允许使用的验证反馈。

#### 怎样验证

一个客户、同一会话或近重复文本归入同一 group，开发 / 验证 / 测试互斥。记录模型、state 模板、判据、阈值和数据版本，才能复现比较。

相关依据：[Autoresearch feature discovery](https://docs.typesafe.ai/cookbooks/autoresearch_feature_discovery)。场景、代码与调优路径为课程改编。

<span id="distillation"></span>



10

领域训练与蒸馏

<span id="title-distillation"></span>

### 把审核过的判断，教给自己的学生模型

[回目录 ↑](#method)

应用场景

售后工单分流已经稳定，但每天重复调用量很大。团队准备训练自有的小分类模型，Jev 负责提出标注建议，人负责修正细分边界。

#### Bad case 问题在哪里

把老师输出直接当真值，或把测试会话一起做成训练数据，会把老师的偏差和数据泄漏带进学生模型。

原做法 · 领域训练与蒸馏 TypeScript

```typescript
export type TicketRow = {
  id: string; group: string; split: "train" | "validation" | "test"; text: string;
};
export const ticketQuestion = choice("按当前请求给工单分流。", {
  refund: "明确请求退款", policy: "询问售后政策", other: "其他或信息不足"
});

export async function bad10(ask: Ask, rows: TicketRow[]) {
  const training = [];
  for (const row of rows) {
    const a = await ask({ text: row.text }, { route: ticketQuestion });
    training.push({ text: row.text, label: selected(a, "route") });
  }
  return training.map(r => JSON.stringify(r)).join("\n");
}
```

#### Good case 改动的主逻辑

本例聚焦蒸馏的标注与数据入口：先排除保留组，生成教师建议，再只导出对当前文本完成审核的标签。训练产物使用独立测试集与老师、原规则基线比较。

修改后 · 领域训练与蒸馏 TypeScript

```typescript
export type TicketLabel = "refund" | "policy" | "other";
export type HumanReview = {
  text: string; label: TicketLabel; reviewer: string;
};
export async function good10(ask: Ask, rows: TicketRow[],
  reviews: ReadonlyMap<string, HumanReview>) {
  // 同一会话或近重复组只要出现在保留集，就不能进入训练。
  const heldOut = new Set(rows.filter(r => r.split !== "train").map(r => r.group));
  const training: { text: string; label: TicketLabel }[] = [];
  const reviewQueue: { id: string; text: string; proposal: string }[] = [];
  for (const row of rows) {
    if (row.split !== "train" || heldOut.has(row.group)) continue;
    const review = reviews.get(row.id);
    if (review?.reviewer.trim() && review.text === row.text) {
      training.push({ text: row.text, label: review.label });
      continue; // 已核对的人工标签优先，不重复请求教师。
    }
    const a = await ask({ text: row.text }, { route: ticketQuestion });
    reviewQueue.push({ id: row.id, text: row.text,
      proposal: selected(a, "route") });
  }
  return { reviewQueue,
    jsonl: training.map(r => JSON.stringify(r)).join("\n") };
}
```

<figure class="tuning-trace"><figcaption>沿一条输入走一遍 <span>教学推演 · 概率为构造值或期望行为</span></figcaption><ol><li>教师建议：refund；人工纠正：policy</li><li>无审核 → 待审队列；保留组 → 排除</li><li>仅已审核记录 → 自有学生训练集</li></ol></figure>

#### 从这份数据到可上线的学生

已审核 JSONL → 转换为学生模型要求的数据格式 → 训练分类头或适配器 → 在独立保留集评估 → 小流量运行并保留回退。可训练模型的工具链有各自的数据和硬件要求；这里用 TypeScript 展开最易被忽略的数据入口，不把数据导出写成“训练完成”。

#### 理解这处改动

输出为自有训练流水线的 JSONL 中间格式，需要映射到所选学生模型的训练器。公开 Jev System One 接口是推理接口；本例没有调用 Jev 微调接口，也没有完成模型训练。

#### 怎样验证

领域训练还要固定学生版本、训练配方和数据许可，比较留出集误判、长尾任务退化、延迟与成本。高频且稳定的任务才值得承担训练与维护成本。

相关依据：[Tev1 training guide](https://github.com/togethercomputer/tev1/blob/main/docs/TRAINING.md)。场景、代码与调优路径为课程改编。

<span id="sources"></span>



## 依据与进一步阅读

TypeSafe 在线文档访问于 2026-10-27，页面未统一标注发布日期。调用字段以访问时契约为准；模型 ID 由使用者固定为账号可用版本。没有沿用 cookbook 的历史性能数字。

-   [TypeSafe · System One REST API](https://docs.typesafe.ai/api/system-one)请求、题型与答案字段
-   [TypeSafe · State](https://docs.typesafe.ai/concepts/state)状态、上下文与示例组织
-   [TypeSafe · Composite scoring](https://docs.typesafe.ai/patterns/composite-scoring)将复杂判断拆为独立维度
-   [TypeSafe · Skill suggestion](https://docs.typesafe.ai/cookbooks/skill_suggestion)候选粗排、详情精判与拒选
-   [TypeSafe · Confidence](https://docs.typesafe.ai/confidence)Noul 概率与 Choice confidence 的区别
-   [TypeSafe · SDE cascade](https://docs.typesafe.ai/cookbooks/sde_cascade)抽取、字段验证与升级流程
-   [TypeSafe · Parallel questions](https://docs.typesafe.ai/cookbooks/parallel_questions)同状态独立问题合批
-   [TypeSafe · Autoresearch feature discovery](https://docs.typesafe.ai/cookbooks/autoresearch_feature_discovery)决策答案作为下游学习特征
-   [Together AI · Tev1 training guide](https://github.com/togethercomputer/tev1/blob/main/docs/TRAINING.md)自有学生训练需使用独立训练工具链

十类工作的范围来自课程负责人提供的调优材料。三阶段归类、场景、代码和验收建议属于课程教学设计。第 10 节引用 Tev1 训练说明只用于说明开放学生模型的训练入口，不表示 Jev 提供相同能力。网页概括文档并回链，不转载来源图表或长段正文。
