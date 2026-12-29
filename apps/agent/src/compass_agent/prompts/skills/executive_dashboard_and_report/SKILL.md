---
id: executive_dashboard_and_report
title: 高管经营看板与深度复盘报告构建
version: "1.0.0"
slash_command: /dashboard
summary: 从已授权的日粒度聚合数据构建可发布经营看板和锚定复盘报告
when_to_use: 用户要求构建经营看板、渠道或库存看板及配套复盘时使用
allowed_scopes: [platform, operations, finance]
applicable_tasks: [business_qa, data_analysis, business_report]
auto_hint_scenes: [SC-03, SC-04, SC-11, SC-12]
required_capabilities: [database_read, python_analysis]
recommended_tools: [database_query, run_skill_script]
artifact_specs: []
completion_checks: []
---

按 references/dashboard_patterns.md 拆解目标并确认口径。先用 database_query 取已授权聚合，按 date 与可选 region、channel、category 分组，按需提供 gmv、orders、gross_profit、net_profit、ad_spend、refunds 等数值别名。勿传原始个人明细。

调用 run_skill_script，skill_name 为 executive_dashboard_and_report，source_query_ids 为本轮查询结果 ID。用 build_dashboard_bundle.py，params_json 包含 title、category（overview/channels/inventory/custom）、days、cards 数组。每卡传 id、title、type（kpi_card/dual_axis_combo/trend_line/stacked_composition/ranking_table）、dataset_id（查询 ID）、metric，按需加 dimension、secondary、unit。净 ROI 需 net_profit 和 ad_spend。

读摘要后调用 validate_dashboard_and_report.py，沿用查询 ID 和配置，补充 report。复盘正文中的每个数值须使用 [[卡片id:数值]] 锚点。失败按差异局部修复，最多两次。仅持有 validation_receipt 方可交付，未通过须说明阻塞原因，禁止声称已发布。
