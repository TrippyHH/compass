# 决策输出实验室

《企业级Agent工程架构实战营》直播课 02、C04／P09 的补充材料，状态 `review`。2026-10-29 随全站迁移为 React，保留教学模型与五种机制内容，交互统一维护在 [src/Lab.jsx](../src/Lab.jsx)。

按[全站说明](../README.md)构建启动，访问 `/decision-output-lab/index.html`；旧 `index-light.html` 进入同一浅色页面。

## 操作

- 五种机制共用一份请求，左侧保持输入，右侧逐步展示数据及响应。
- 1–5 切换机制、左右键切步骤、空格播放或暂停；每步 6/10/15 秒，可选循环。控件获得焦点时使用自身键盘行为。
- 切换“文档过时 / 线上故障”；第四种机制可增加“其他”候选，第五种可开关问题交流。
- 概率由 ECharts 绘制；可选空间流程展开后加载 Three.js，可拖动观察。文字步骤始终可用。
- 减少动态效果时关闭自动演示，保留手动分步；手机布局改为上下结构。

## 唯一源

- [content.mjs](content.mjs)：请求、逐步记录、响应映射、五种机制说明及来源。
- [model.mjs](model.mjs)：统一驱动概率的纯函数教学模型。
- [model.test.mjs](model.test.mjs)、[flow.test.mjs](flow.test.mjs)：数值与步骤一致性验证，随全站 `npm test` 运行。

全部数值是可计算的教学构造，不执行模型调用，不表示厂商内部实现或真实性能。原先的 Anatomy 展示层已由 React / Three.js 替代，原始版本保留于改版前 ZIP；不再依赖外部 Anatomy skill 构建。机制依据继续见 [RQ08](../../../research/reports/rq_08_decision_output_animation.md)。
