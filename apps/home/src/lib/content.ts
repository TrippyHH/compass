export const navigation = [
  { href: "/", label: "首页" },
  { href: "/product", label: "产品" },
  { href: "/architecture", label: "技术架构" },
  { href: "/scaffold", label: "项目脚手架" },
  { href: "/course", label: "课程任务" },
  { href: "/resources", label: "课程资料" },
  { href: "/learning", label: "学习指南" },
  { href: "/practice", label: "跟随开发" },
  { href: "/assignments", label: "课程作业" },
] as const;

export const courseName = "企业级Agent工程架构实战营";

export const analysisCases = [
  ["01", "快速问数", "一个问题，得到有口径的答案"],
  ["02", "多维下钻", "沿区域、渠道、商品逐层定位"],
  ["03", "文件分析", "清洗、关联并解释上传的数据"],
  ["04", "指标对账", "说明两份报表为何不一致"],
  ["05", "经营诊断", "建立假设，寻找支持与反证"],
  ["06", "深度研究", "跨来源组织复杂问题的证据"],
  ["07", "预测分析", "呈现区间、假设与适用边界"],
  ["08", "实验分析", "评价实验设计与结果可信度"],
  ["09", "因果分析", "区分相关性与可支持的因果"],
  ["10", "报告生产", "将分析沉淀为可复用产物"],
  ["11", "主动监控", "从持续信号触发新的分析"],
  ["12", "分析应用", "把分析变成可交互的工具"],
] as const;
