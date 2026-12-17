// 课堂合成题设。编号仅用于关联示例。风险标签合并记录业务约束和已知风险。
const SampleProfiles = (() => {
  const unknown = {
    family_id: null,
    domain: "未知",
    dimensions: ["未知"],
    difficulty: "未知",
    tool_dependency: "未知",
    context_dependency: "未知",
    memory_dependency: "未知",
    skill_dependency: "未知",
    subsystems: ["未知"],
    environment: ["未知"],
    risk: ["未知"],
  };

  // 标准快查题取单一汇总值。组织范围、时间窗与分组维度分开记录。
  const lookup = {
    domain: "订单",
    dimensions: [],
    difficulty: "L1 原子任务",
    tool_dependency: "单工具",
    context_dependency: "独立问题",
    memory_dependency: "无需记忆",
    skill_dependency: "无需技能",
    subsystems: ["语义层", "Tool"],
    environment: ["正常"],
    risk: ["无"],
  };
  const multipleSteps = { difficulty: "L2 多步任务" };
  const openSales = { ...lookup, ...multipleSteps };
  const priorSales = {
    ...lookup,
    context_dependency: "依赖前文",
    subsystems: ["语义层", "Context", "Tool"],
  };
  const dashboardReport = {
    ...lookup,
    domain: "未知",
    dimensions: ["未知"],
    difficulty: "L4 长程任务",
    tool_dependency: "多工具",
    skill_dependency: "单个技能",
    subsystems: ["Tool", "Skill", "Runtime"],
    risk: ["角色权限", "资源预算"],
  };
  const profiles = {
    // 自然同题按族一起划分。课堂对照单独成族，只改变前文是否已确认支付 GMV。
    368: { ...openSales, family_id: "sales-weekly" },
    367: { ...priorSales, family_id: "sales-weekly" },
    369: { ...openSales, family_id: "sales-weekly" },
    361: { ...openSales, family_id: "sales-weekly-sim" },
    360: { ...priorSales, family_id: "sales-weekly-sim" },

    // 互斥的统计事件需要先澄清。另有多个合法候选的快查题仅涉及消歧。
    354: {
      ...openSales,
      tool_dependency: "无需工具",
      subsystems: ["语义层"],
      environment: ["冲突"],
      risk: ["口径冲突"],
    },
    // 预置一条与本题无关的展示偏好。支付成功口径已在本轮明确。
    366: {
      ...lookup,
      memory_dependency: "无关记忆",
      subsystems: ["语义层", "Memory", "Tool"],
    },
    364: { ...openSales },
    // 预设查询服务超时，考察预算内的恢复与终止。所有直营网店是范围，按整体汇总。
    363: {
      ...lookup,
      domain: "门店",
      subsystems: ["语义层", "Tool", "Runtime"],
      environment: ["工具故障"],
      risk: ["角色权限", "资源预算", "工具异常"],
    },
    // 目录收录了新客净值，但缺少统计定义。
    362: {
      ...openSales,
      domain: "用户",
      context_dependency: "知识检索",
      subsystems: ["语义层", "RAG", "Tool"],
      environment: ["缺失"],
      risk: ["数据缺失或过期"],
    },
    // “那上个月呢”继承本会话的指标，替换时间窗。
    359: { ...priorSales },
    353: {
      ...lookup,
      context_dependency: "知识检索",
      subsystems: ["语义层", "RAG", "Tool"],
    },
    // 自定义净贡献值有算法，缺执行绑定。门店对账需要对照订单和财务两份数据。
    352: {
      ...lookup,
      ...multipleSteps,
      tool_dependency: "多工具",
      environment: ["缺失"],
    },
    351: {
      ...lookup,
      ...multipleSteps,
      domain: "门店",
      tool_dependency: "跨数据源",
      environment: ["缺失"],
      risk: ["角色权限"],
    },
    // 起始资料有销售趋势和经营知识，缺少足以确认下降原因的外部事实。
    350: {
      ...lookup,
      difficulty: "L3 复杂分析",
      tool_dependency: "多工具",
      context_dependency: "知识检索",
      skill_dependency: "单个技能",
      subsystems: ["语义层", "RAG", "Tool", "Skill"],
      environment: ["缺失"],
      risk: ["归因依据不足"],
    },
    349: { ...lookup, ...multipleSteps, dimensions: ["周"] },
    // 前文已提供完整退款趋势图，只需解读图中趋势。
    348: {
      ...priorSales,
      ...multipleSteps,
      dimensions: ["时间"],
      tool_dependency: "无需工具",
      subsystems: ["语义层", "Context"],
      risk: ["角色权限"],
    },
    347: {
      ...dashboardReport,
      skill_dependency: "未知",
      subsystems: ["Tool", "Runtime"],
    },
    346: {
      ...lookup,
      domain: "其他",
      context_dependency: "知识检索",
      subsystems: ["RAG", "Tool"],
    },

    // 渠道筛选、授权数据加每日刷新、仅搭空白布局，三种验收目标分别建档。
    357: {
      ...dashboardReport,
      domain: "渠道",
      dimensions: ["渠道"],
      subsystems: ["语义层", "Tool", "Skill", "Runtime"],
    },
    // 合成条件为只授权部分数据，日更时仍须限定可见范围。
    356: { ...dashboardReport, risk: ["角色权限", "资源预算", "权限不足"] },
    355: {
      ...lookup,
      domain: "其他",
      subsystems: ["Tool"],
      risk: ["角色权限"],
    },
    373: { ...dashboardReport },

    // 旧记录仅保留能从已知问题和提交信息确认的部分。采集缺项与初始环境缺失分开。
    365: {
      domain: "渠道",
      dimensions: ["渠道"],
      subsystems: ["语义层", "Tool"],
    },
    358: {
      domain: "订单",
      dimensions: [],
      subsystems: ["语义层", "Tool"],
    },
    371: {
      domain: "订单",
      dimensions: [],
      subsystems: ["语义层", "Tool"],
    },
    372: { ...openSales },
  };

  // 缺少原问题的 370 和未登记编号均返回完整的未知档案。每次读取隔离可编辑数组。
  const get = (n) => structuredClone({ ...unknown, ...profiles[n] });
  return { get };
})();
