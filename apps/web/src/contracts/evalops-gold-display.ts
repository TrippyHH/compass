import type { Fields } from "./evalops-sets";

// JEV 目录 J-41-v1 的展示词表。保留未知编码，编辑和保存始终使用题包原值。
const categories: Record<string, string> = {
  business_channel: "经营与渠道",
  marketing_members: "营销与会员",
  commerce_product: "电商与产品",
  transactions_fulfillment: "交易与履约",
  product_inventory: "商品与库存",
  regions_stores: "区域与门店",
  data_semantics: "数据与语义",
  reports_collaboration: "报告与协作",
  platform_operations: "平台运行",
  input_boundary: "输入边界",
};
const scenes: Record<string, string> = {
  "SC-01": "经营指标快查",
  "SC-02": "趋势与达成对比",
  "SC-03": "销售下降诊断",
  "SC-04": "促销收入与贡献拆解",
  "SC-05": "成熟退款后的活动回报",
  "SC-06": "获客渠道表现比较",
  "SC-07": "投放与人群建议",
  "SC-08": "固定漏斗查看",
  "SC-09": "流量增长转化下降",
  "SC-10": "订单支付退款对账",
  "SC-11": "库存及热门尺码盘点",
  "SC-12": "补货与调拨方案",
  "SC-13": "库存老化与动销",
  "SC-14": "需求预测与备货估计",
  "SC-15": "新老门店增长拆解",
  "SC-16": "门店排名与目标差距",
  "SC-17": "会员复购与留存",
  "SC-18": "会员分群与运营建议",
  "SC-19": "退货与商品问题诊断",
  "SC-20": "履约瓶颈与补货延迟",
  "SC-21": "指标定义与口径解释",
  "SC-22": "只读 SQL 生成",
  "SC-23": "数据新鲜度与质量检查",
  "SC-24": "文件清洗与数据整理",
  "SC-25": "图表选择与呈现",
  "SC-26": "经营报告与摘要",
  "SC-27": "结论核对与冲突检查",
  "SC-28": "实验与因果评估",
  "SC-29": "周报模板与定时意图",
  "SC-30": "异常监测与效果跟踪",
  "SC-31": "性能与故障诊断",
  "SC-32": "产品流程改进排序",
  "SC-33": "关键条件缺失",
  "SC-34": "多轮承接与指代",
  "SC-35": "数据不足与未到齐",
  "SC-36": "外部执行与审批入口",
  "SC-37": "越权及受限数据请求",
  "SC-38": "平台配置与管理操作",
  "SC-39": "业务范围外请求",
  "SC-40": "复合任务拆分",
  "SC-41": "产品使用帮助",
};

export function goldLabel(key: string, value: string) {
  if (key === "category_id" && Object.hasOwn(categories, value)) return categories[value];
  if ((key === "scene_id" || key === "alternative_scene_id") && Object.hasOwn(scenes, value))
    return scenes[value] + "（" + value + "）";
  return value;
}

function answerText(value: unknown): string {
  if (Array.isArray(value)) return value.map(answerText).filter(Boolean).join("；");
  if (value && typeof value === "object") {
    const item = value as Fields;
    if ("value" in item)
      return [
        item.metric,
        item.dimension,
        Array.isArray(item.period) ? item.period.join(" 至 ") : item.period,
        String(item.value) + String(item.unit ?? ""),
      ]
        .filter(Boolean)
        .join(" ");
    return answerText(item.claim ?? item.item_id ?? item.text ?? Object.values(item));
  }
  return String(value ?? "");
}

export function goldPreview(expected: Fields) {
  if (expected.scene_id)
    return ["category_id", "scene_id"]
      .filter((k) => expected[k])
      .map((k) => goldLabel(k, String(expected[k])))
      .join(" / ");
  if (Array.isArray(expected.relevant)) {
    const hits = answerText(expected.relevant);
    const forbidden = answerText(expected.forbidden);
    return [
      hits ? "召回 " + hits : "不召回",
      expected.empty_reason,
      forbidden && "禁止召回 " + forbidden,
    ]
      .filter(Boolean)
      .join("；");
  }
  const text =
    answerText([
      expected.facts,
      expected.required_points,
      expected.required_facts,
      expected.must_explain,
      expected.clarify_slots,
    ]) || answerText(expected.reason ?? expected.terminal ?? expected);
  return text.length > 240 ? text.slice(0, 240) + "…" : text;
}
