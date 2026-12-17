// Course-authored fixtures. Expected answers never enter provider requests.
export const DEFAULT_MODEL = 'jev-latest';
export const DEEPSEEK_MODEL = 'deepseek-flash';
export const basicState = '上周买的运动鞋小了一码，想换成 43 码。前天已经联系过客服，今天还没收到回复，请转人工帮我处理。';
const department = { type: 'choice', instructions: '这条消息应该交给哪个客服团队？', criteria: {
  sales: '购买前的产品咨询', after_sales: '已购买商品的退换货与售后处理', logistics: '仅查询配送进度或物流异常',
} };
const priority = { type: 'score', instructions: '按处理时效评估这条售后请求的优先级。', criteria: [
  '普通：首次咨询，无时间要求', '优先：重复联系但未表达紧急期限', '紧急：明确人身安全风险或即将到期的处理期限',
] };
const human = { type: 'noul', instructions: '用户是否明确要求人工客服？', criteria: { true: '明确要求转人工或找真人处理', false: '只询问商品或流程，没有要求人工' } };
const repeat = { type: 'noul', instructions: '用户是否表示此前已就同一售后问题联系过客服？' };
const request = (state, questions) => ({ model: DEFAULT_MODEL, state, questions });

export const customerMessage = '鞋签收第 9 天，今天第一次在客厅试穿。右脚后跟里面那道接缝像硬刺，走两步就把袜子勾出丝，左脚完全没事。码数正好。我担心寄回去又被说穿过不给退，能不能换一双同码的？别直接给我退钱。照片晚点补。';
const policy = {
  no_reason: '普通尺码、喜好问题适用签收 7 天内无理由流程。',
  quality: '签收 15 天内出现疑似做工或材料异常，可进入质量审核；超出 7 天无理由期限不影响该审核入口。',
  execution: '未经证据审核，不得直接承诺退款或换货；审核中不得自动拒绝。仅室内试穿不直接等同于人为损坏。',
};
export const caseFacts = { product: '运动鞋', days_since_delivery: 9, use: '用户自述仅室内试穿', evidence_status: '照片未提交，尚无检验结论', inspection: 'pending', available_capabilities: ['收集照片', '创建质量审核工单', '人工复核'] };
// The two requests share the exact same state, question ID and candidate IDs.
// Only the question wording and option descriptions change.
const ecommerceState = () => ({
  customer_message: customerMessage,
  facts: structuredClone(caseFacts),
  policy: structuredClone(policy),
});
export function baselineRequest() {
  return request(ecommerceState(), {
    route: { type: 'choice', instructions: '根据客户反馈，选择合适的售后处理方式。', criteria: {
      refund: '退货退款：退回商品，退回货款。',
      exchange: '换货处理：客户希望更换有问题的商品。',
      quality_review: '质量审核：已确认属于商品质量问题的售后。',
      reject: '不予受理：已超过售后期限的商品。',
      human_review: '人工处理：问题原因尚不确定、材料不全，需要先核实的售后。',
    } },
  });
}
export function optimizedRequest() {
  return request(ecommerceState(), {
    route: { type: 'choice', instructions: '依据店铺规则和当前处理状态，选择客服现在应进入的一个处理环节。区分客户最终希望的结果与当前可以执行的动作；结合上下文理解担忧、否定和实际诉求。先核对是否有具体异常线索，再核对审核状态及政策期限。', criteria: {
      refund: '直接退款：客户明确要求退回货款，并且所需证据已审核通过、退款条件已满足。否定退款或担心被拒绝的表述不属于退款申请。',
      exchange: '直接换货：客户明确希望更换商品，并且换货条件已满足、所需审核已完成。仅表达换货意愿，尚不足以进入直接执行环节。',
      quality_review: '进入质量审核：客户描述了具体的疑似做工或材料异常，仍在质量问题受理期限内，但照片、检验或审核尚未完成。先收集证据并建立审核工单；无须先确认质量责任。普通无理由期限与质量受理期限分别判断。',
      reject: '不予受理：已核对全部适用售后政策，确认没有可受理路径，且必要审核已完成。超过无理由期限、仅室内试穿或暂缺照片，都不足以单独作出拒绝决定。',
      human_review: '人工澄清：现有事实无法确定适用路径、诉求冲突或需求超出现有能力。已能识别具体质量线索、仅待补充审核材料时，按质量审核流程处理。',
    } },
  });
}
export const expectedOptimized = { route: 'quality_review' };
export const scenarios = [
  { id: 'choice', group: '01 · 核心题型', title: 'Choice · 客服分流', tag: '三选一', description: '从用户的换货诉求中选择处理团队。修改原话，观察选项分布如何变化。', body: request(basicState, { department }), expected: { department: 'after_sales' } },
  { id: 'score', group: '01 · 核心题型', title: 'Score · 处理优先级', tag: '有序评分', description: '按三个有序等级评估优先级。Score 是等级索引的加权值，可落在两个等级之间。', body: request(basicState, { priority }) },
  { id: 'noul', group: '01 · 核心题型', title: 'Noul · 人工诉求', tag: '是的概率', description: '判断是否明确要求人工。返回 0–1 的值，本 Demo 使用 0.5 作为业务布尔值分界。', body: request(basicState, { needs_human: human }), expected: { needs_human: true } },
  { id: 'multiple', group: '02 · 多个问题', title: '一份输入，四个判断', tag: '混合题型', description: '共享同一条客户消息，同时完成分流、优先级、人工诉求和重复催办判断。各题独立判断。', body: request(basicState, { department, priority, needs_human: human, repeated_contact: repeat }) },
  { id: 'baseline', group: '03 · 电商专业判断', title: 'Choice · 优化前', tag: '模糊描述', description: '同一售后上下文，问题目标笼统，换货、质量审核与人工处理的边界交叉。', body: baselineRequest(), expected: expectedOptimized },
  { id: 'optimized', group: '03 · 电商专业判断', title: 'Choice · 优化后', tag: '明确边界', description: '保持上下文和五个候选项不变，只明确问题目标与各选项的适用条件。', body: optimizedRequest(), expected: expectedOptimized },
  { id: 'benchmark', group: '04 · 性能对比', title: 'JEV × DeepSeek', tag: '独立串行批次', description: '用优化后的同一电商案例，同时请求 JEV 与 DeepSeek。打开弹窗后选择轮次并启动，两路各自串行推进；观察原始输出与进度，主界面累计比较耗时和准确率。', body: optimizedRequest(), expected: expectedOptimized },
];
