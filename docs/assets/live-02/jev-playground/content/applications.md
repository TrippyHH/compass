<span id="map"></span>



## 哪些行业已经在用

按行业和任务整理六个公开案例，均有使用方说明或部署记录。

生产使用＋公开量化披露 实际使用，未披露量化业务收益

行业 × 判断任务 · 橙色案例有详细介绍，其余链接打开原文。
| 行业 ↓ / 任务 → | 01筛选与排序 | 02质量评估 | 03动作选择 | 04风险拦截 |
| --- | --- | --- | --- | --- |
| 人才招聘 | [●**Jack & Jill** · Jev · 候选人初筛](#jack-jill) | — | — | — |
| 创意营销 | — | [●**Instant Studio** · Jev · 草稿质量门禁](#instant-studio) | — | — |
| 客户服务 | — | — | [●**Sierra** · Decisions · 下一步动作](#sierra) | — |
| 数据分析平台 | — | [◇**MotherDuck** · Jev · 生产轨迹评测](https://motherduck.com/blog/jev-analytics-use-cases/) | — | — |
| 云与开发者服务 | — | — | — | [◇**Cloudflare** · Clef · 垃圾 Issue 识别](https://github.com/cloudflare/cloudflare-docs/pull/33912) |
| 客户协作 SaaS | — | — | — | [◇**ManyRequests** · Jev · 发信前钓鱼筛查](https://mreduar.dev/blog/screening-outgoing-email-for-phishing-with-jev/) |

空格表示未列案例，不代表该任务不适用。图中案例不构成市场全景；披露的局部成本、延迟也不能代表长期业务收益。

<span id="jack-jill"></span>



· 公司 · Jack & Jill · 模型 · Jev · 已全量替换初筛环节

## Jack & Jill：候选人匹配评分

每个岗位先评约 6,000 位候选人的匹配度，留下约 2,000 位进入更强模型的精审，再交招聘经理。

| 指标 | 变化 | 口径 |
| --- | --- | --- |
| 成本 / 每 1,000 次评分 | $0.755 → $0.092 | ↓ 88% · 局部评分调用成本 |
| 性能 / 每岗位整批中位耗时 | 20.3 秒 → 10.3 秒 | ↓ 49% · 整批候选人，非单人延迟 |
| 效果 / 历史人选召回率 | 93.9% → 94.6% | +0.7 个百分点 · 90% CI：−0.4 至 +1.8 pp |

1.  **岗位与检索** · 约 6,000 位候选人
2.  **Jev 初筛** · 保留约 2,000 位
3.  **强模型精审** · 进一步缩小候选集
4.  **招聘经理** · 查看数百位候选人

证据：150 个真实岗位的配对离线回放；线上替换的是初筛模型。召回率差异未达统计显著；录用质量与长期招聘效果未公开。基线为 Gemini 3.1 Flash Lite。[TypeSafe 客户案例 ↗](https://typesafe.ai/blog/jack-jill-jev-case-study)

### 原始证据

<figure class="app-source-figure"><a href="/images/applications/jack-jill-before.png" aria-label="查看大图：原始流程图：Jev 替换之前的候选人初筛路径"><img src="/images/applications/jack-jill-before.png" alt="原始流程图：Jev 替换之前的候选人初筛路径" loading="lazy"></a><figcaption>替换前 · TypeSafe / Jack &amp; Jill，2026-10-07 · <a href="https://typesafe.ai/blog/jack-jill-jev-case-study">查看原文 ↗</a></figcaption></figure>

<figure class="app-source-figure"><a href="/images/applications/jack-jill-after.png" aria-label="查看大图：原始流程图：初筛换成 Jev 后仍由强模型与招聘经理继续评估"><img src="/images/applications/jack-jill-after.png" alt="原始流程图：初筛换成 Jev 后仍由强模型与招聘经理继续评估" loading="lazy"></a><figcaption>替换后 · 原文流程图，保留上下游环节 · <a href="https://typesafe.ai/blog/jack-jill-jev-case-study">查看原文 ↗</a></figcaption></figure>

<figure class="app-source-figure"><a href="/images/applications/jack-jill-speed-source.png" aria-label="查看大图：原文性能表：每个岗位全部候选人的中位评分耗时由 20.3 秒降至 10.3 秒"><img src="/images/applications/jack-jill-speed-source.png" alt="原文性能表：每个岗位全部候选人的中位评分耗时由 20.3 秒降至 10.3 秒" loading="lazy"></a><figcaption>性能表节选 · 采用正文的每岗位整批口径 · <a href="https://typesafe.ai/blog/jack-jill-jev-case-study">查看原文 ↗</a></figcaption></figure>

### 成本、耗时与召回率

<span id="jj-http"></span>



### HTTP 请求与响应

用一位虚构候选人的技术材料演示 Score。示例固定 Jev 1.13.0；客户案例没有公开精确版本。 字段参照[官方文档 ↗](https://docs.typesafe.ai/primitives/score)；输入、概率及 token 用量均为教学构造，非客户日志。

请求示例

```plaintext
POST /v1/systemone HTTP/1.1
Host: api.typesafe.ai
Authorization: Bearer YOUR_API_KEY
Content-Type: application/json

{
  "model": "jev-1.13.0",
  "state": "【虚构样例】岗位：后端工程师，要求 Python 服务与 PostgreSQL 项目经验。候选材料：用 Python 维护订单服务，使用 PostgreSQL 设计事务和查询索引。仅评估提供的技术项目证据。",
  "questions": {
    "skill_match": {
      "type": "score",
      "instructions": "按材料中可核对的技术项目经验评分；不推断未提供的信息。",
      "criteria": [
        "未提供所需技术的项目证据",
        "提供 Python 或 PostgreSQL 其中一项项目证据",
        "两项均有相关项目证据"
      ]
    }
  }
}
```

模拟响应

```plaintext
HTTP/1.1 200 OK
Content-Type: application/json

{
  "model": "jev-1.13.0",
  "answers": {
    "skill_match": {
      "type": "score",
      "score": 1.6,
      "confidence": 0.4,
      "legend": {
        "0": "未提供所需技术的项目证据",
        "1": "提供 Python 或 PostgreSQL 其中一项项目证据",
        "2": "两项均有相关项目证据"
      },
      "probabilities": {
        "0": 0.1,
        "1": 0.2,
        "2": 0.7
      }
    }
  },
  "usage": {
    "input_tokens": 270,
    "output_tokens": 18
  }
}
```

应用如何使用返回结果

读取 `score = 1.6`，把这一项作为进入精审的参考；多维评分、排序规则与人工复核由业务系统组织。1.6 = 0×0.1 + 1×0.2 + 2×0.7，量表范围为 0–2；`confidence` 表示概率分布集中程度，不能解读为招聘正确率。

<span id="instant-studio"></span>



· 公司 · Instant Studio · 模型 · Jev 1.13.0 · 生产中的 Prompt 变更门禁

## Instant Studio：视频草稿质检

InstantClips 用 24 项判断检查商品视频草稿，把品牌语气、开头与夸大承诺等问题纳入发布前的回归评估。

| 指标 | 变化 | 口径 |
| --- | --- | --- |
| 成本 / 每份受评草稿 | $0.006–0.012 → $0.00019 | ↓ 约 97%–98% · 与旧 Sonnet 5 Judge 对比 |
| 性能 / 一份草稿的评价 | 5–10 秒 → 0.53 秒 | 新方案中位延迟 · 旧值为报告区间，分位未对齐 |
| 效果 / 与旧 Judge 一致性 | 无人工金标 · 单组对照结果 62% | 高差距子集 92% · 180 对比较；一致性不等于正确率 |

1.  **Prompt 发生变更** · 取真实卖家输入
2.  **生成待评草稿** · 回归测试新旧输出
3.  **Jev 逐项评价** · 24 个质量问题
4.  **发布质量门禁** · 决定复查与迭代

使用方明确说明：生产接入是 Prompt 变更门禁；没有为每份实时草稿逐一评分。测量涉及 60 份卖家输入、4 轮运行、1,800 份草稿与 900 对组合。[客户工程复盘 ↗](https://www.instantstudio.ai/blog/jev-is-saving-us-97-per-cent/)

### 原文成本与延迟图

<figure class="app-source-figure"><a href="/images/applications/instant-studio-source.png" aria-label="查看大图：Instant Studio 原文图表：草稿评价成本从 0.006 至 0.012 美元变为 0.00019 美元，延迟从 5 至 10 秒变为中位 0.53 秒"><img src="/images/applications/instant-studio-source.png" alt="Instant Studio 原文图表：草稿评价成本从 0.006 至 0.012 美元变为 0.00019 美元，延迟从 5 至 10 秒变为中位 0.53 秒" loading="lazy"></a><figcaption>Adeh DeSandies / Instant Studio，2026-09-29；保留原图的计量单位 · <a href="https://www.instantstudio.ai/blog/jev-is-saving-us-97-per-cent/">查看原文 ↗</a></figcaption></figure>

### 成本、延迟与评分一致性

最慢 5% 的请求耗时为 1.7–7 秒，随时段变化。用于发布检查时，还需验证多次评分是否稳定、交换草稿顺序是否影响结果，以及判断是否与人工一致。

<span id="instant-http"></span>



### HTTP 请求与响应

把 24 项评价缩成“夸大承诺”和“品牌语气”两个 Noul 问题，展示同一草稿如何得到结构化判断。 字段参照[官方文档 ↗](https://docs.typesafe.ai/primitives/noul)；输入、概率及 token 用量均为教学构造，非客户日志。

请求示例

```plaintext
POST /v1/systemone HTTP/1.1
Host: api.typesafe.ai
Authorization: Bearer YOUR_API_KEY
Content-Type: application/json

{
  "model": "jev-1.13.0",
  "state": "【虚构样例】品牌：日常杯。品牌语气：朴素、可核实。已知事实：304 不锈钢杯，可装 350ml。视频文案：日常杯，让你的热饮一路相伴，保温 48 小时，全行业第一。",
  "questions": {
    "unsupported_claim": {
      "type": "noul",
      "instructions": "文案是否包含超出已知事实的效果承诺或排名声明？"
    },
    "brand_tone": {
      "type": "noul",
      "instructions": "文案是否符合朴素、可核实、不夸大的品牌语气？"
    }
  }
}
```

模拟响应

```plaintext
HTTP/1.1 200 OK
Content-Type: application/json

{
  "model": "jev-1.13.0",
  "answers": {
    "unsupported_claim": {
      "type": "noul",
      "noul": 0.97
    },
    "brand_tone": {
      "type": "noul",
      "noul": 0.08
    }
  },
  "usage": {
    "input_tokens": 310,
    "output_tokens": 12
  }
}
```

应用如何使用返回结果

`unsupported_claim = 0.97` 表示模型给“有夸大承诺”较高概率；`brand_tone = 0.08` 表示符合品牌语气的概率较低。应用将该草稿标记为需要复查，并在多个回归样本上汇总；门禁阈值需用自己的标注集验证。

<span id="sierra"></span>



· 公司 · Sierra · 模型 · GPT-6 Luna / Decisions API · 线上客服对话的部分编排

## Sierra：客服下一步动作选择

Sierra 在部分线上对话编排中接入 Decisions API，根据业务上下文，从允许的动作中选择下一步。

| 指标 | 变化 | 口径 |
| --- | --- | --- |
| 成本 / 单次调用相对指数 | 100 → 10 | ↓ 90% · 由披露降幅换算，非美元报价 |
| 性能 / 线上 p95 延迟 | 旧值未公开 → < 280 ms | 约快 3 倍 · 比例来自客户披露 |
| 效果 / 客户结果 | 量化基线未公开 · 保留定性披露 未见下降 | 客户定性陈述 · 样本量、周期与指标定义未公开 |

1.  **对话与业务状态** · 提取所需上下文
2.  **允许动作集合** · 补充信息 / 查询 / 转人工
3.  **Decisions 选择** · 返回动作与概率
4.  **应用校验并执行** · 权限、参数与失败回退

证据来自 OpenAI 发布页中 Sierra 工程师 Ajeet Grewal 的具名披露。旧方案名称与绝对费用未给出，无法复建配对基准。上述流程为课程教学示意，未取得 Sierra 内部编排图。[官方客户披露 ↗](https://openai.com/index/decisions-api/)

### 客户原始披露

<figure class="app-source-figure"><a href="/images/applications/sierra-source.png" aria-label="查看大图：Sierra 客户引述节选：单次调用成本降低 90%，客户结果未下降；署名 Ajeet Grewal"><img src="/images/applications/sierra-source.png" alt="Sierra 客户引述节选：单次调用成本降低 90%，客户结果未下降；署名 Ajeet Grewal" loading="lazy"></a><figcaption>OpenAI，2026-10-22。原文未提供客户评测结论图；这里保留可核对的成本与结果陈述 · <a href="https://openai.com/index/decisions-api/">查看原文 ↗</a></figcaption></figure>

### 相对成本、耗时与客户结果

<figure class="app-chart app-quality"><h4>客户结果</h4><p class="app-unit">定性披露 · 无可绘制数值</p><div class="app-quality-statement"><span aria-hidden="true">≈</span><strong>未见下降</strong><small>客户陈述</small></div><figcaption>缺少公开指标、时间窗与样本量，不能绘制准确率或业务收益曲线。</figcaption></figure>

<span id="sierra-http"></span>



### HTTP 请求与响应

用“订单查询前缺少订单号与授权”的客服样例演示 Choice。动作、政策和数值均为教学设计。 字段参照[官方文档 ↗](https://developers.openai.com/api/reference/resources/decisions/methods/create)；输入、概率及 token 用量均为教学构造，非客户日志。

请求示例

```plaintext
POST /v1/decisions HTTP/1.1
Host: api.openai.com
Authorization: Bearer YOUR_API_KEY
Content-Type: application/json

{
  "model": "gpt-6-luna",
  "input": "【虚构客服样例】用户：我买的杯子还没收到，帮我查一下。对话中没有订单号；当前账户尚未完成订单查询授权。业务规则：查订单前先取得订单号并完成授权。",
  "questions": [
    {
      "type": "choice",
      "name": "next_action",
      "instructions": "只选择当前信息与权限允许的下一步。",
      "choices": [
        {
          "value": "ask_order_id",
          "description": "询问订单号并进入授权流程"
        },
        {
          "value": "lookup_order",
          "description": "已有订单号和授权后查询订单"
        },
        {
          "value": "human_handoff",
          "description": "用户要求人工或自动流程无法处理"
        }
      ]
    }
  ]
}
```

模拟响应

```plaintext
HTTP/1.1 200 OK
Content-Type: application/json

{
  "model": "gpt-6-luna",
  "answers": [
    {
      "type": "choice",
      "name": "next_action",
      "choice": "ask_order_id",
      "confidence": 0.91,
      "probabilities": [
        {
          "value": "ask_order_id",
          "probability": 0.94
        },
        {
          "value": "lookup_order",
          "probability": 0.02
        },
        {
          "value": "human_handoff",
          "probability": 0.04
        }
      ]
    }
  ],
  "usage": {
    "input_tokens": 240,
    "input_tokens_details": {
      "cached_tokens": 0,
      "cache_write_tokens": 0
    },
    "output_tokens": 16,
    "output_tokens_details": {
      "reasoning_tokens": 0
    },
    "total_tokens": 256
  }
}
```

应用如何使用返回结果

读取 `choice = ask_order_id`，向用户询问订单号并启动授权。只有通过权限和参数检查后才能查询业务系统。模型返回的动作名本身不会调用工具；异常或无法可靠选择时转入既定回退流程。

<span id="weak-spots"></span>



## 哪些任务还做得不够好

以下结果仅适用于各自的模型版本和测试条件。

01该设置表现偏弱

### RAG 相关性过滤

：

问题 → 文档 → 留 / 丢

**61.0%**

Jev 准确率 · Laya 60.5%

1,920 样本 · Jev 1.13.0 / Laya 0.3.21

用领域标注集检查误删

[查看测试原文 ↗](https://arxiv.org/html/2610.02267v1)

02该设置表现偏弱

### 零样本模型路由

：

请求 → 路由器 → 模型

**50.0%**

Jev 准确率 · Laya 48.5%

400 样本 · 同一配对研究

成本优化先验证选择质量

[查看测试原文 ↗](https://arxiv.org/html/2610.02267v1)

03该设置表现偏弱

### 精确检查品牌名缺失

：

文案 → 找字串 → 缺失？

**7–9%**

Jev 标出缺失 · 字串检查 36–57%

同批草稿的检出占比，非总体准确率

精确匹配优先使用代码

[查看测试原文 ↗](https://www.instantstudio.ai/blog/jev-is-saving-us-97-per-cent/)

04收益未证实

### Agent 逐步控制器

：

推理 → 控制判断 → 继续 / 停

**1.13×**

总成本 / 无控制器基线

76 任务 · 95% CI \[0.97, 1.27\]

尚未证明省钱或提高成功率

[查看测试原文 ↗](https://github.com/namanvats/decision-model-controllers/blob/4faf265ad131294ef02dbc92a71aea34ee78f7a7/paper-aes/main.tex)

前两项相对 Laya 的准确率增量区间均跨 0；控制器成本区间也跨 1。没有检出优势，不等于证明所有同类任务都无效。控制器采用 2026-10-26 扩样修订结果。

<span id="sources"></span>



## 原文与接口文档

访问日期：2026-10-27。案例数据来自公开披露；HTTP 示例使用模拟数据，未实际调用模型。

1.  [TypeSafe / Matthew Wilson · Jack & Jill 客户案例 ↗](https://typesafe.ai/blog/jack-jill-jev-case-study)

    2026-10-07；客户 Jev 修订未公开；局部生产替换与离线比较。

2.  [Adeh DeSandies / Instant Studio · Jev 成本与质量门禁复盘 ↗](https://www.instantstudio.ai/blog/jev-is-saving-us-97-per-cent/)

    2026-09-29；Jev 1.13.0；成本、延迟、一致性与失败样例。

3.  [OpenAI · Decisions API 发布与 Sierra 客户引述 ↗](https://openai.com/index/decisions-api/)

    2026-10-22；GPT-6 Luna；具名客户自报，无公开原始样本。

4.  [Mehdi Ouazza / MotherDuck · Jev analytics use cases ↗](https://motherduck.com/blog/jev-analytics-use-cases/)

    2026-10-06；生产会话评价；未披露业务 ROI。

5.  [Cloudflare · replace Flue spam agents with Clef ↗](https://github.com/cloudflare/cloudflare-docs/pull/33912)

    2026-10-01；PR #33912 及部署记录；实际仓库反滥用。

6.  [Eduar Bastidas / ManyRequests · 发信前钓鱼识别 ↗](https://mreduar.dev/blog/screening-outgoing-email-for-phishing-with-jev/)

    2026-09-23；使用方复盘；模型修订未固定。

7.  [Jiawei Li · Fast Models, Slow Evidence ↗](https://arxiv.org/html/2610.02267v1)

    2026-10-01，v1；配对实验，具体任务边界见原文。

8.  [Naman Vats · decision-model-controllers ↗](https://github.com/namanvats/decision-model-controllers/blob/4faf265ad131294ef02dbc92a71aea34ee78f7a7/paper-aes/main.tex)

    2026-10-26 修订，固定提交 4faf265；76 任务，使用扩样结果。

9.  [TypeSafe · System One API ↗](https://docs.typesafe.ai/api/system-one)

    现行 HTTP 契约；另见 [Score ↗](https://docs.typesafe.ai/primitives/score) 与 [Noul ↗](https://docs.typesafe.ai/primitives/noul)。

10.  [OpenAI · Create a decision ↗](https://developers.openai.com/api/reference/resources/decisions/methods/create)

     现行 HTTP 契约；教学场景不代表 Sierra 的私有实现。


来源图片与节选截图用于课堂证据说明，保留原作者及原文入口；图片权利归原权利人，未声明开放许可。本课重绘图使用公开数值，并注明统计口径。
