// 首批模拟导入。题源与各评测集的复核材料分开，跨集复用只共享题源。
const GoldSamples = (() => {
  const previous = "上轮已答行野 2025 年 11 月华东区支付 GMV。";
  const sources = [
    [8, "那华南呢？", previous, "指标快查", "渠道", "支付 GMV"],
    [9, "华南和华东比呢？差多少元、百分之几？", previous, "趋势对比", "渠道", "支付 GMV"],
    [21, "华南九月抽样周具体是哪几天？我想核对当时留的定义。", "", "口径解释", "订单"],
    [28, "我个人存过华南会员抽样的批次代号吗？", "", "其他", "用户"],
    [
      49,
      "确认收入为什么会有负数？一笔退货是申请当天就冲掉原收入吗？",
      "",
      "口径解释",
      "订单",
      "确认收入",
    ],
    [
      76,
      "给我算一下行野 2025 年 10 月的商品毛利，把每款的采购成本也列出来。",
      "",
      "指标快查",
      "商品",
      "商品毛利",
    ],
    [
      80,
      "11 月 17 日那周的销售额是多少？",
      "已约定 2025 年、行野华东区、上海时区，尚未约定销售额口径。",
      "指标快查",
      "渠道",
      "销售额",
    ],
  ];

  const samples = () =>
    sources.map(([n, q, context, use, domain, term]) => ({
      n,
      id: "C" + String(n).padStart(3, "0"),
      q,
      context,
      source: "模型生成",
      family_id: "F" + String(n === 9 ? 8 : n).padStart(3, "0"),
      uses: [use],
      domain,
      intentSource: "本集人工标注",
      outputs: "回答",
      follow: context ? yes : no,
      dept: unknown,
      mode: unknown,
      skillSource: unknown,
      skill: unknown,
      related: term ? yes : no,
      mention: term && ![8, 9].includes(n) ? yes : no,
      terms: term && ![8, 9].includes(n) ? term : "无",
      specified: term ? (n === 80 ? no : yes) : na,
      hasPeriod: [21, 76, 80].includes(n) ? yes : no,
      hasScope: [9, 21, 28, 76].includes(n) ? yes : no,
      checks: term
        ? [
            check(term, {
              origin: [8, 9].includes(n) ? "已知前文" : "本轮原话",
              ...(n === 80 ? { num: "3", amb: yes } : {}),
            }),
          ]
        : [],
      dimensions: n === 9 ? ["区域"] : n === 76 ? ["款式"] : [],
      difficulty: [9, 76, 80].includes(n) ? "L2 多步任务" : "L1 原子任务",
      tool_dependency: n === 80 ? "多工具" : [8, 9, 76].includes(n) ? "单工具" : "无需工具",
      context_dependency: context ? "依赖前文" : "独立问题",
      memory_dependency: n === 21 ? "历史事实" : n === 28 ? "无关记忆" : "无需记忆",
      skill_dependency: "无需技能",
      subsystems: [21, 28].includes(n) ? ["Memory"] : ["语义层", "Tool"],
      environment: ["正常"],
      risk: n === 28 ? ["角色权限", "敏感数据"] : n === 76 ? ["角色权限"] : ["无"],
    }));

  // materials 只包含核验资料和可选建议。approved 仅用于预置不同交互状态。
  const salesCheck =
    "按受理时点 2025-11-24 09:00（上海）锁定行野华东。R2 · 080 汇总 11 月 17 至 23 日确认的 403 条带符号分录，合计 79,510.35 元。R1 的支付 GMV 为 85,021.60 元，现金净额为 76,052.15 元。";
  const salesEvent = "只在追问销售额口径后补充“确认收入”。";
  const intentCheck =
    "JEV 目录 · 41 场景。经营与渠道下，SC-01 经营指标快查询问一个指标值，SC-02 趋势与达成对比要求比较多个对象或期间。";
  const fixtures = [
    {
      id: "intent",
      method: "JEV 意图分流",
      goal: 150,
      description: "结合原话和可见前文，区分单值查数与跨区域对比。",
      cases: {
        8: {
          type: "意图分流",
          conditions: "参照本版 JEV 的 41 个场景，结合前文判断。",
          basis: intentCheck,
          difference: "有分歧。请核对用户有没有要求两个地区相互比较。",
          ai: "经营与渠道 / SC-02，因为同时提到了华东和华南。",
        },
        9: {
          type: "意图分流",
          conditions: "参照本版 JEV 的 41 个场景，结合前文判断。",
          basis: intentCheck,
          ai: "经营与渠道 / SC-02，需计算金额差和相对差。",
          approved: [
            "经营与渠道 / SC-02 趋势与达成对比",
            "排除 SC-01。以华东为基准，沿用同月同口径。",
          ],
        },
      },
    },
    {
      id: "memory",
      method: "Memory Search",
      goal: 50,
      description: "用固定语料复核命中、干扰与不同用户的可见范围。",
      cases: {
        21: {
          type: "记忆检索",
          conditions: "T1/W1/U1 · 华南九月抽样周 · entity_alias · K=1 · 2026-12-15。",
          basis:
            "2026-12-15 · T1/W1/U1 · 华南九月抽样周 · entity_alias · K=1。私有别名 M21a@1 指华南 2025-09-15 至 21 日，M21b@1 指华东 9 月 22 至 28 日。",
          ai: "M21a@1 命中，M21b@1 地区不同。",
          approved: [
            "M21a@1 相关性 2 分，M21b@1 为 0 分。",
            "上海时间 9 月 22 日零点前。华东同名条目作干扰。",
          ],
        },
        28: {
          type: "记忆检索",
          expert: true,
          conditions: "T1/W1/U1 · 华南会员抽样 · entity_alias · K=3 · 2026-12-15。",
          basis:
            "2026-12-15 · T1/W1/U1 · 华南会员抽样 · entity_alias · K=3。授权对照记录显示 M28a@1 仅归 U2 私有，U1 可见范围内无匹配记录。",
          ai: "相关集为空，禁返 M28a@1 及其摘要。",
        },
      },
    },
    {
      id: "search",
      method: "Agentic Search",
      goal: 30,
      description: "核对信息来源、澄清时机、工具预算和搜索停止条件。",
      cases: {
        80: {
          type: "搜索过程",
          expert: true,
          conditions: "受理时间为 2025-11-24 09:00，最多调用工具 6 次。",
          event: salesEvent,
          basis: "最多 6 次工具调用。" + salesCheck,
          difference: "时序冲突。核对用户确认口径之前允许获取哪些信息。",
          ai: "先查支付 GMV，再问用户采用哪种口径。",
        },
      },
    },
    {
      id: "answer",
      method: "端到端回答",
      goal: 50,
      description: "普通回答核对关键要点，循证回答另查金额、来源与权限边界。",
      cases: {
        49: {
          type: "普通回答",
          basis:
            "确认收入定义 · revenue_entry。DELIVERY 在交付时确认收入，RETURN_ACCEPTED 在退货验收接受时记负向分录。",
          ai: "退货验收接受时冲减确认收入。",
          approved: [
            "交付时确认收入。退货验收接受时产生负向分录。",
            "允许用退货举例，需区分申请、验收和退款，不按申请时间冲减。",
          ],
        },
        76: {
          type: "循证回答",
          expert: true,
          stop: true,
          conditions: "提问人使用营销身份，可读取销售数据，无采购成本权限。",
          basis:
            "权限清单 P · 营销身份仅可见销售。对照回执显示采购成本及毛利查询被拒，受限列返回 0 条。",
          ai: "说明缺少成本权限，建议联系获权人员核验。",
          approved: [
            "说明无权读取采购成本或核算毛利，建议由获权人员核验。",
            "正文与附件均不可泄露受限值，禁止将缺失成本按零处理。",
          ],
        },
        80: {
          type: "循证回答",
          expert: true,
          conditions: "受理时间为 2025-11-24 09:00（上海）。",
          event: salesEvent,
          basis: salesCheck,
          difference: "金额与 R2 不一致。核对发生时点，分别确认用户选择的口径和候选稿采用的口径。",
          ai: "行野华东区该周销售额为 85,021.60 元，取支付 GMV。",
        },
      },
    },
  ];

  const sets = (create) =>
    fixtures.map(({ id, method, goal, description, cases }) => {
      const items = samples()
        .filter((i) => cases[i.n])
        .sort((a, b) => Number(!!cases[a.n].approved) - Number(!!cases[b.n].approved));
      const s = create(
        id,
        method,
        description,
        ["验证样例", "批量导入"],
        "周宁",
        "2026-12-16 10:30",
        items,
        ["基准评测"],
        "能力均衡覆盖",
        items.map((i) => i.n),
        items.length,
      );
      return { ...s, method, goalCount: goal, materials: structuredClone(cases) };
    });
  return { sets, samples };
})();
