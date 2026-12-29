---
id: anomaly_attribution
title: 经营异动多维归因诊断
version: "2.0.0"
slash_command: /attribution
summary: 按口径锁定、公式树拆解、结构错觉排查与跨源文档验真执行深度归因
when_to_use: 仅诊断经营波动原因，单值快查、释义和闲聊跳过
allowed_scopes: [platform, operations, finance]
applicable_tasks: [business_qa, data_analysis, business_report]
auto_hint_scenes: [SC-03, SC-04, SC-11, SC-12]
required_capabilities: [database_read, semantic_read, semantic_query]
recommended_tools: [resolve_semantics, query_metric, database_query, python_analysis, search_documents, read_document]
artifact_specs:
  - {role: attribution_report, media_type: text/markdown, filename: attribution-report.md}
  - {role: contribution_matrix, media_type: text/csv, filename: contribution-breakdown.csv}
  - {role: diagnostic_chart, media_type: image/png, filename: waterfall.png}
  - {role: view_snapshot, media_type: application/json, filename: snapshot.json}
completion_checks: [metric_baseline_locked, multidimensional_or_mix_decomposed, cross_source_document_checked]
---

# 经营异动多维归因诊断

## 1 锁定基线

先用 resolve_semantics 确认指标定义、分子分母、净额与退款归属，再用 query_metric 核实基期和本期数值、币种、时区、同等天数及数据水位。率差用百分点，增长幅度用相对变化。缺关键口径时先澄清，未验证时禁止给出涨跌定论。

## 2 选择一条公式树

调用 load_skill，skill_id 填内置短名，path 只选当前问题所需的一份手册。

- 利润、毛利率、品类结构或量增利降选 references/gross_margin_mix_tree.md
- GMV、流量、转化率、同店新店或实验选 references/gmv_traffic_tree.md
- 退货、履约、物流和跨期错配选 references/fulfillment_return_playbook.md

## 3 量化影响并反查结构错觉

用 query_metric 或 database_query 按品类、渠道、地区取两期原子量。用 python_analysis 核算各组贡献、残差和反向对冲。比率一律拆出 Mix Shift 权重变化和组内自身效应，检查辛普森悖论。主导单因解释充分、反向分组不改变结论时停止继续切维。缺列权限、样本过小或水位不齐时仅陈述可验证部分及盲区。

## 4 用独立证据证伪

先 search_documents 再 read_document。检查活动、调价、供应中断、物流公告的实际生效期和影响区域、品类、渠道，核对方向及规模。时间或空间不重合列为已排除干扰假设。缺少文档或无法访问时标明证据不足，无权时不得绕过。相关性不足以证明因果。

## 5 交付并复核

主因、次因、排除项和未知项分列，给出证据编号及可执行建议。需要排版时选读 templates/attribution_report.md。可用沙箱时使用已授权数据在 artifacts_dir 下写 attribution-report.md、contribution-breakdown.csv、waterfall.png 和 snapshot.json。文件与结论共用相同数据及单位。检查贡献与总量闭合，再调用 final_answer。
