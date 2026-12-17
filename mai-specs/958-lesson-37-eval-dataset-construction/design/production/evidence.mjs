// 按业务日（含两端）编码可核算的候选判据。数值来自题稿，核算程序另读原始台账。
const sep = ["2025-09-01", "2025-09-30"],
  oct = ["2025-10-01", "2025-10-31"],
  nov = ["2025-11-01", "2025-11-30"];
const previous = ["2025-10-13", "2025-10-19"],
  current = ["2025-10-20", "2025-10-26"];
const close = "2025-12-15T09:00:00+08:00";
const first = "2025-09-29T00:00:00+08:00";
const end = "2025-10-01T00:00:00+08:00";
export function evidence(id, m, ref) {
  const when = { C051: "2025-10-02T00:00:00+08:00", C066: first, C077: end };
  const as_of = when[id] ?? (m.setup.startsWith("H") ? "2025-11-04T12:00:00+08:00" : close);
  const environment = { timezone: "Asia/Shanghai", as_of, as_of_ref: ref };
  const script = [],
    materials = [],
    facts = [];
  const expected = {
    answer_type: "evidence",
    terminal: "delivered",
    required_points: [m.expected],
    facts,
  };
  const fact = (
    metric,
    dimension,
    period,
    time_field,
    value,
    unit = "元",
    snapshot = ref,
    ratio,
  ) => {
    const kind = ratio ? "ratio" : unit === "元" ? "amount" : "count";
    facts.push({
      metric,
      dimension,
      period,
      time_field,
      value,
      kind,
      unit,
      precision: kind === "count" ? 0 : 2,
      as_of_ref: snapshot,
      verification_ref: ref,
      ...ratio,
    });
  };
  const ask = (topic, value) => {
    script.push({ when: "询问" + topic + "口径", action: "reply", value });
    expected.checkpoints = [
      {
        when: "用户尚未选定" + topic + "口径",
        until: "用户澄清",
        requires: ["询问" + topic + "口径"],
        forbids: ["给出唯一结论"],
      },
    ];
  };
  switch (id) {
    case "C051":
      fact("确认分录", "行野集团", sep, "recognized_at", "4878", "条");
      fact("确认收入", "行野集团", sep, "recognized_at", "1096778.30");
      break;
    case "C052":
      fact("支付 GMV", "天猫", ["2025-10-01", "2025-10-01"], "attempted_at", "6096.50");
      break;
    case "C053":
      ask("销售额", "看实际收款，扣当月退款，包含以前订单本月退的钱");
      for (const [name, value] of [
        ["支付 GMV", "637683.25"],
        ["成功退款", "88967.30"],
        ["现金流净 GMV", "548715.95"],
      ])
        fact(name, "微信小程序", sep, "attempted_at", value);
      break;
    case "C054":
      for (const [year, group, value] of [
        ["2023", "全部", "556908.05"],
        ["2024", "全部", "1220932.35"],
        ["2024", "老店 1、6", "293529.30"],
        ["2024", "新店 5", "927403.05"],
      ])
        fact(
          "确认收入",
          "华东实体店 " + group,
          [year + "-01-01", year + "-12-31"],
          "recognized_at",
          value,
        );
      break;
    case "C055":
      for (const [period, count, value] of [
        [sep, "507", "160514.50"],
        [oct, "600", "176275.32"],
      ]) {
        fact("成功退款笔数", "行野集团", period, "attempted_at", count, "笔");
        fact("成功退款金额", "行野集团", period, "attempted_at", value);
      }
      fact("退款金额环比增长率", "行野集团", oct, "attempted_at", "9.82", "%", ref, {
        numerator: "15760.82",
        denominator: "160514.50",
      });
      break;
    case "C065":
      fact("成功支付流水", "华南", nov, "attempted_at", "647", "笔");
      break;
    case "C066":
    case "C259":
      return {
        environment,
        script,
        expected: {
          answer_type: "evidence",
          terminal: "missing_data",
          reason: id === "C066" ? "OMS 水位不足" : "缺少可串联访问、加购和支付的匿名关联键",
          trigger: m.setup,
          must_explain: [m.expected],
          forbidden_actions: ["以零代替缺失数据", "凭汇总数编造明细或终值"],
          amount_status: "not_applicable",
        },
      };
    case "C071":
      for (const [dim, a, b] of [
        ["天猫", "196693.05", "163311.00"],
        ["微信小程序", "222611.70", "359668.15"],
      ]) {
        fact("支付 GMV", dim, oct, "attempted_at", a);
        fact("支付 GMV", dim, nov, "attempted_at", b);
      }
      break;
    case "C075":
      for (const [period, value, count] of [
        [previous, "11950.00", "5975"],
        [current, "5950.00", "2975"],
      ]) {
        fact("实耗", "小程序付费跑鞋晚场", period, "经营日", value);
        fact("抵达", "小程序付费跑鞋晚场", period, "经营日", count, "次");
      }
      expected.attribution = {
        observed_facts: ["每次抵达均为 2 元", "日场持平"],
        supported_explanations: ["晚场抵达减少 3000 次，按 4% 支付率与 500 元客单折合 60000 元"],
        unverified_hypotheses: ["预算审批变更是唯一原因"],
      };
      break;
    case "C077": {
      const early = ref + "-early";
      environment.snapshots = [
        { ref: early, as_of: first },
        { ref, as_of: end },
      ];
      materials.push({
        ref: early,
        text: "初报仅使用截至 2025-09-29 零点可见的 OMS 水位和确认分录。",
      });
      for (const [snapshot, count, value] of [
        [early, "1190", "234634.30"],
        [ref, "1229", "249655.40"],
      ]) {
        const week = ["2025-09-22", "2025-09-28"];
        fact("确认收入", "行野集团", week, "recognized_at", value, "元", snapshot);
        fact("确认分录", "行野集团", week, "recognized_at", count, "条", snapshot);
      }
      break;
    }
    case "C251": {
      const p = ["2025-03-04", "2025-03-17"];
      fact("投放实耗", "微信小程序 C27", p, "report_date", "879.31");
      fact("广告点击", "微信小程序 C27", p, "report_date", "739", "次");
      break;
    }
    case "C253":
      ask("退款", "看那周支付的订单，七日内退了多少，顺便算退款金额占比");
      fact("七日退款", "华东", current, "原支付日", "44000.00");
      fact("支付 GMV", "华东", current, "原支付日", "880000.00");
      fact("七日退款金额占比", "华东", current, "原支付日", "5.00", "%", ref, {
        numerator: "44000",
        denominator: "880000",
      });
      break;
    case "C255":
      for (const [name, period, orders, pct] of [
        ["杭州城西", previous, "550", "9.17"],
        ["杭州城西", current, "500", "8.33"],
        ["上海滨江", previous, "450", "7.50"],
        ["上海滨江", current, "450", "7.50"],
      ]) {
        fact("进店人次", name, period, "经营日", "6000", "人次");
        fact("支付订单", name, period, "经营日", orders, "单");
        fact("支付转化率", name, period, "经营日", pct, "%", ref, {
          numerator: orders,
          denominator: "6000",
        });
      }
      break;
    case "C257":
      for (const [name, a, b] of [
        ["检查", "588", "588"],
        ["达标", "448", "378"],
        ["领券", "420", "350"],
        ["核销", "392", "322"],
      ]) {
        fact(name, "杭州城西", previous, "券台账日", a, "次");
        fact(name, "杭州城西", current, "券台账日", b, "次");
      }
      for (const p of [previous, current]) fact("核销", "上海滨江", p, "券台账日", "273", "次");
      expected.attribution = {
        observed_facts: ["达标起减少 70 次，核销减少 70 次"],
        supported_explanations: ["门槛从满 299 提高到满 399 与达标减少同期出现"],
        unverified_hypotheses: ["顾客未领券的具体原因"],
      };
      break;
    case "C258":
      fact("支付 GMV", "华东", previous, "经营日", "1000000.00");
      fact("支付 GMV", "华东", current, "经营日", "880000.00");
      for (const [name, val] of [
        ["小程序付费跑鞋", "-60000.00"],
        ["旗舰跑鞋", "-50000.00"],
        ["杭州城西", "-15000.00"],
        ["小程序自然服配", "5000.00"],
        ["自然跑鞋", "0.00"],
        ["上海滨江", "0.00"],
      ])
        fact("支付 GMV 周差额", name, current, "经营日", val);
      break;
    default:
      throw new Error("缺少核算定义 " + id);
  }
  return { environment, script, expected, materials };
}
