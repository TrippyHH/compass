# 968 · 资料与决策索引

| 素材 | 来源 | 用途 |
| --- | --- | --- |
| [需求](../spec/PRD.md)及[原型](../spec/contextops-prototype.html) | 第 26 课 spec，版本 8fe6bd6edf21 | BR-01 至 BR-07、AC-971-01 至 AC-971-08、交互目标 |
| [技术方案](../design/TECH_DESIGN.md)及[附录](../design/CODE_DESIGN.md) | 同版 design | 数据所有权、同步检查、遥测白名单、权限及回放边界 |
| [个人实施记录](../IMPLEMENTATION.md) | 个人 practice/L25 的 dc87c6ec | L24 整轮选择及压缩、L25 目标账本、调度接管、租户和工作区校验 |

只参考上述官方需求和设计，未采用官方实现、测试或评审。课程需求编号保留 971，个人练习编号为 968。个人工作副本仅将代码设计附录的五处 Markdown 行末双空格换成等价的反斜线换行，原始课程快照不变。

## 关键决策

[设计评审](../review/design_review.md)记录权限冲突和个人分支适配。按 PRD 的角色范围实施。摘要保留期先取 30 天，快照 14 天，均可配置。与 Badcase 关联的到期快照仅允许通过受控管理员回放入口重新鉴权使用。

<!-- compass-source L26 8fe6bd6edf2152f2cce7b4933c2daf3ab9ec1732 design -->

## 课程参考 · L26 · 8fe6bd6edf21

[个人 PRD](../spec/PRD.md) · [个人技术方案](../design/TECH_DESIGN.md)
