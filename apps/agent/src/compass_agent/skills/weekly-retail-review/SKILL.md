# 每周经营复盘

用户要求例会周报或标准复盘时使用。按需求确定基准周和本周，日期不清楚时先澄清。分别调用 retail_sales 查询两段单期渠道数据，compareTo 设为 null，结束日不含当日。查询后调用 build_weekly_review，传入 baseline 和 current。使用脚本收据调用 submit_weekly_review。若某周查无数据，同样运行脚本以确认缺口。说明可核对的结果，跟踪建议以脚本返回的变化和缺口为依据。
