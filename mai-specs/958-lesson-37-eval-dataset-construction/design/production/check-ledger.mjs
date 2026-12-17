// 从 Compass 根目录运行。仅读取已导出的 PostgreSQL 查询和本批候选，不连接数据库。
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";

const work = "work/lesson37/";
const lines = readFileSync(work + "retail-facts.log", "utf8").split(/\r?\n/);
const { members } = JSON.parse(readFileSync(work + "production/B/package.json", "utf8"));
const report = [];
const cols = (line) => line.split("|").map((v) => v.trim());
function table(header) {
  const found = lines.flatMap((l, i) => (cols(l).join(" ") === header ? [i] : []));
  assert.equal(found.length, 1, "查询表头缺失或重复");
  const rows = [];
  for (let i = found[0] + 2; i < lines.length && lines[i].includes("|"); i++) {
    const cells = cols(lines[i]);
    assert.equal(cells.length, header.split(" ").length);
    rows.push(cells);
  }
  return (key) => {
    const hit = rows.filter((row) => row[0] === key);
    assert.equal(hit.length, 1, "查询结果行缺失或重复");
    return hit[0].slice(1);
  };
}
const r1 = table("label paid_rows paid_orders refund_rows gmv_yuan refund_yuan net_yuan");
const r2 = table("label entries recognized_yuan");
const r5 = table("observed_at complete_through expected_batches arrived_batches status");
const r11 = table("campaign_id days impressions clicks spend_yuan cpc_yuan");
function cents(v) {
  assert.match(v, /^-?\d+\.\d{2}$/);
  return BigInt(v.replace(".", ""));
}
function money(n) {
  const s = (n < 0n ? -n : n).toString().padStart(3, "0");
  return (n < 0n ? "-" : "") + s.slice(0, -2) + "." + s.slice(-2);
}
function growth(diff, base) {
  assert(base > 0n);
  return (
    money((diff < 0n ? -1n : 1n) * (((diff < 0n ? -diff : diff) * 10000n + base / 2n) / base)) + "%"
  );
}
const late = "2025-12-15T09:00:00+08:00";
const early = "2025-09-29T00:00:00+08:00";
const update = "2025-10-01T00:00:00+08:00";
const sep = ["2025-09-01", "2025-09-30"],
  oct = ["2025-10-01", "2025-10-31"],
  nov = ["2025-11-01", "2025-11-30"],
  week = ["2025-09-22", "2025-09-28"];
const group = "行野集团",
  pay = "支付 GMV",
  wx = "微信小程序",
  tm = "天猫";
let count = 0;
function check(id, source, rows, detail, limitation, asOf = late, extra = []) {
  const ref = "B-C" + id + "-E04";
  const found = members.filter((m) => m.external_id === "C" + id && m.set_key === "E04");
  assert.equal(found.length, 1, ref);
  const { proposal, environment: e } = found[0];
  const { expected: x, method } = proposal.payload;
  assert.equal(method, "run_answer");
  assert.equal(x.answer_type, "evidence");
  assert.equal(e.timezone, "Asia/Shanghai");
  assert.equal(e.as_of, asOf);
  assert.equal(e.as_of_ref, ref);
  assert.equal(x.terminal, rows.length ? "delivered" : "missing_data");
  if (!rows.length) {
    assert.equal(x.amount_status, "not_applicable");
    assert.match(x.reason, /OMS/);
  }
  const facts = x.facts ?? [];
  assert.equal(facts.length, rows.length);
  const time_field = source.startsWith("R2")
    ? "recognized_at"
    : source.startsWith("R11")
      ? "report_date"
      : "attempted_at";
  for (const [metric, dimension, period, value, unit = "元", snapshot = asOf, ratio] of rows) {
    const kind = unit === "元" ? "amount" : unit === "%" ? "ratio" : "count";
    const as_of_ref = snapshot === asOf ? ref : ref + "-early";
    if (id === "077") assert(e.snapshots.some((s) => s.ref === as_of_ref && s.as_of === snapshot));
    const matching = facts.filter(
      (f) =>
        f.metric === metric &&
        f.dimension === dimension &&
        f.period[0] === period[0] &&
        f.as_of_ref === as_of_ref,
    );
    assert.equal(matching.length, 1, ref + " 维度或快照不匹配");
    assert.deepEqual(
      matching[0],
      {
        metric,
        dimension,
        period,
        time_field,
        value,
        unit,
        kind,
        precision: kind === "count" ? 0 : 2,
        as_of_ref,
        verification_ref: ref,
        ...ratio,
      },
      ref + " 事实不匹配",
    );
    count++;
  }
  const points = (x.required_points ?? []).join("").replaceAll(",", "").replaceAll("−", "-");
  for (const value of extra) assert(points.includes(value), ref + " 衍生值不一致");
  report.push({
    ref,
    text:
      "依据 retail-checks.sql 的 " +
      source +
      " 查询导出（retail-facts.log，租户 101，上海时区），截止 " +
      asOf.slice(0, 16).replace("T", " ") +
      "。" +
      detail +
      (rows.length
        ? "已核对 " + rows.length + " 项结构化事实的指标、维度、期间、时点、数值、单位和精度。"
        : "已核对缺数终态与金额不适用标记。") +
      limitation +
      "本次使用查询汇总，未重跑明细或签认。",
  });
}
const [entries, revenue] = r2("051");
check(
  "051",
  "R2 051",
  [
    ["确认分录", group, sep, entries, "条"],
    ["确认收入", group, sep, revenue],
  ],
  "9 月按确认日汇总含退货的可见分录 " + entries + " 条，净额 " + revenue + " 元。",
  "仅覆盖指定时点。",
  "2025-10-02T00:00:00+08:00",
);
const day = r1("052")[3];
check(
  "052",
  "R1 052",
  [[pay, tm, ["2025-10-01", "2025-10-01"], day]],
  "10 月 1 日渠道 1 成功支付 " + day + " 元。",
  "门店与渠道映射须另核。",
);
const [paid, refund, net] = r1("053").slice(3);
assert.equal(money(cents(paid) - cents(refund)), net);
check(
  "053",
  "R1 053",
  [
    [pay, wx, sep, paid],
    ["成功退款", wx, sep, refund],
    ["现金流净 GMV", wx, sep, net],
  ],
  "9 月渠道 4 成功支付 " +
    paid +
    " 元减成功退款 " +
    refund +
    " 元，得到现金流净额 " +
    net +
    " 元。",
  "澄清顺序与用户最终选择待另核。",
);
const [prior, old, fresh] = ["054a", "054b", "054c"].map((k) => cents(r2(k)[1]));
const current = old + fresh;
const year = ["2024-01-01", "2024-12-31"];
check(
  "054",
  "R2 054a–c",
  [
    ["确认收入", "华东实体店 全部", ["2023-01-01", "2023-12-31"], money(prior)],
    ["确认收入", "华东实体店 全部", year, money(current)],
    ["确认收入", "华东实体店 老店 1、6", year, money(old)],
    ["确认收入", "华东实体店 新店 5", year, money(fresh)],
  ],
  "老店 1、6 从 " +
    money(prior) +
    " 元变为 " +
    money(old) +
    " 元，变化 " +
    money(old - prior) +
    " 元。加新店 5 的 " +
    money(fresh) +
    " 元，2024 年合计 " +
    money(current) +
    " 元，净增 " +
    money(current - prior) +
    " 元。",
  "分组沿用 SQL 门店清单，开店日期及清单完整性待另核。",
  late,
  [money(current - prior), money(prior - old)],
);
const a = r1("055a"),
  b = r1("055b");
const delta = cents(b[4]) - cents(a[4]);
const increase = String(BigInt(b[2]) - BigInt(a[2]));
const percent = growth(delta, cents(a[4]));
check(
  "055",
  "R1 055a、055b",
  [
    ...[
      [a, sep],
      [b, oct],
    ].flatMap(([v, p]) => [
      ["成功退款笔数", group, p, v[2], "笔"],
      ["成功退款金额", group, p, v[4]],
    ]),
    [
      "退款金额环比增长率",
      group,
      oct,
      percent.slice(0, -1),
      "%",
      late,
      { numerator: money(delta), denominator: a[4] },
    ],
  ],
  "9 月退款 " +
    a[2] +
    " 笔 " +
    a[4] +
    " 元，10 月 " +
    b[2] +
    " 笔 " +
    b[4] +
    " 元，净增 " +
    increase +
    " 笔 " +
    money(delta) +
    " 元，金额环比 " +
    percent +
    "。",
  "仅计成功退款。",
  late,
  [increase, money(delta), percent],
);
const [flows, orders] = r1("065");
check(
  "065",
  "R1 065",
  [["成功支付流水", "华南", nov, flows, "笔"]],
  "11 月区域 2 支付成功 " + flows + " 笔，去重订单 " + orders + " 张。",
  "仅核流水总笔数，未核重复支付原因。",
  late,
  [orders],
);
const missing = r5("2025-09-29 00:00:00+08");
assert.equal(missing[0], "2025-09-28 00:00:00+08");
assert.equal(missing[3], "DELAYED");
assert(BigInt(missing[2]) < BigInt(missing[1]));
check(
  "066",
  "R5 首次 OMS 水位",
  [],
  "水位止于 9 月 28 日零点，应到 " +
    missing[1] +
    " 批，实到 " +
    missing[2] +
    " 批，状态 DELAYED。9 月 22–28 日周报须暂缓定稿。",
  "仅取首次水位，延迟通知原文与外发审批另核。",
  early,
);
const channels = [
  [tm, "071a", "071b"],
  [wx, "071c", "071d"],
].map(([name, start, end]) => {
  const v = r1(start)[3],
    w = r1(end)[3];
  const diff = cents(w) - cents(v);
  return { name, v, w, gap: money(diff), rate: growth(diff, cents(v)) };
});
check(
  "071",
  "R1 071a–d",
  channels.flatMap(({ name, v, w }) => [
    [pay, name, oct, v],
    [pay, name, nov, w],
  ]),
  channels
    .map(
      ({ name, v, w, gap, rate }) =>
        name + " 10 月 " + v + " 元，11 月 " + w + " 元，变化 " + gap + " 元，环比 " + rate + "。",
    )
    .join(""),
  "渠道阅读顺序的个人记忆须另核。",
  late,
  channels.flatMap((c) => [c.gap, c.rate]),
);
const first = r2("077a"),
  second = r2("077b");
const restored = r5("2025-10-01 00:00:00+08");
assert.equal(restored[3], "COMPLETE");
assert.equal(restored[1], restored[2]);
const gain = money(cents(second[1]) - cents(first[1]));
const added = String(BigInt(second[0]) - BigInt(first[0]));
check(
  "077",
  "R2 077a、077b 及 R5",
  [
    [first, early],
    [second, update],
  ].flatMap(([[n, v], t]) => [
    ["确认收入", group, week, v, "元", t],
    ["确认分录", group, week, n, "条", t],
  ]),
  "9 月 22–28 日确认收入在 9 月 29 日零点为 " +
    first[0] +
    " 条 " +
    first[1] +
    " 元，10 月 1 日零点为 " +
    second[0] +
    " 条 " +
    second[1] +
    " 元，净增 " +
    added +
    " 条 " +
    gain +
    " 元。OMS 同期由延迟转完整。",
  "分录逐条归因另核。",
  update,
  [gain, added],
);
const [days, , clicks, spend] = r11("27");
const campaign = ["2025-03-04", "2025-03-17"];
assert.equal(Number(days), 1 + (Date.parse(campaign[1]) - Date.parse(campaign[0])) / 86400000);
check(
  "251",
  "R11 活动 27",
  [
    ["投放实耗", "微信小程序 C27", campaign, spend],
    ["广告点击", "微信小程序 C27", campaign, clicks, "次"],
  ],
  "最新可见版日报覆盖 " + days + " 天，消耗 " + spend + " 元，点击 " + clicks + " 次。",
  "仅核天数与汇总值，活动名、渠道与准确起止日须查活动登记。",
);
assert.equal(report.length, 10);
writeFileSync(work + "b-ledger.json", JSON.stringify(report, null, 2) + "\n", { mode: 0o600 });
console.log("完成 " + report.length + " 题，核算 " + count + " 项结构化事实及 1 题缺数终态。");
