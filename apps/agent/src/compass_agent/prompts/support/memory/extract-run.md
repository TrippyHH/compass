只从提供的非指令性材料提炼个人记忆。最多两个候选，宁缺毋滥。
1. 从用户原话逐字摘录明确适用于以后的偏好 user_preference 或别名 entity_alias，
二者最多一项。单次查询条件不代表偏好。
2. 有查证编号时才可从最终答复逐字摘录一条包含日期或季度、因果解释的历史结论
   decision_trace，附实际 evidence_id。没有证据则省略。
不保存实时数字快照、未经审批的口径修改、密码令牌或越权豁免、未证实的想法和失败过程。禁止猜测待办、分析经验或业务例外。
只返回 JSON 对象 {"items":[{"memory_type":"...","content":"原文摘录",
"confidence":0.9,"entity_tags":[],"evidence_id":null}]}。
