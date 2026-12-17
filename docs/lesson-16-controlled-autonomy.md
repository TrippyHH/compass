# 第 16 课 · 受控自主执行

从分析 Chat 发送普通对比问题，或点击「先列计划 · 渠道与商品诊断」填入预置问题。预置问题使用第 15 课的两个时段。发送后，同一个 Run 可以先查渠道再查商品，也可以先登记计划。展开输入框上方的计划查看进度。结束后在对话中查看已核验的结论、CSV 或停止原因。

## 本地配置

1. 按 [第 15 课运行说明](lesson-15-agent-run.md)准备分析工作区、可用主模型和托管 Retail 只读连接。课堂对照沿用同一发布版本和 `a_east` 只读身份。
2. 配置 Flash 分类模型及支持工具调用的主生成模型。为每个实际使用的 Provider 在 Agent 的 `COMPASS_AUTONOMY_MODEL_PROFILES` 中填写一个 JSON 对象。
3. 核验档案后设置 `COMPASS_CONTROLLED_AUTONOMY_ENABLED=true` 并重启 Agent。开启时分析 Run 使用 Flash 分类，主模型沿用 Chat 的固定或系统优化选择。关闭开关可恢复 M1 行为。

| 字段                                | 含义                                                                                     |
| ----------------------------------- | ---------------------------------------------------------------------------------------- |
| `provider_id`、`binding_version`    | 对应 Agent 模型配置中的 UUID 和绑定版本。更新模型绑定后重新核对档案。                    |
| `sdk_model`、`api_base`             | 模型的实际 SDK 标识和绑定端点。使用 SDK 默认端点时 `api_base` 为空字符串。               |
| `input_tokens`、`output_tokens`     | 经验证的输入计费上界、适配器支持的完整输出上界。分类请求使用 512，主生成请求使用 2,048。 |
| `input_microusd`、`output_microusd` | 最高适用单 Token 费率，单位微美元。必须覆盖失败尝试、推理与其他纳入档案的计费用量。      |

正常课堂档为 20 个主模型轮次、40 个工具动作、160,000 Token、500,000 微美元和 180 秒 Run 期限。每次 Attempt 都检查余额，未知回执按上界结算。档案缺失、连接覆写、版本或型号不匹配时，Run 在对应模型出站前停止。实际付费档案由部署方核验协议和费率后启用。测试使用受控上游，不会发送付费请求。

## 课堂路径

选择课内预置后可编辑问题、计划开关、轮次和时限。最多两轮与五秒超时的限制由 Runtime 执行。完成或取消后可查看本次终态。

| 场景               | 观察点                                                                                       |
| ------------------ | -------------------------------------------------------------------------------------------- |
| 直接查询           | 使用普通对比问题，查询通过后获得 `queryId`，结论通过 `submit_analysis` 核验。                |
| 先规划             | 使用预置问题。首个 SQL 前登记 Todo，按渠道、商品依赖执行。只有输入框上方的面板显示计划更新。 |
| 数据缺失或核验失败 | 受控模型根据观察选择重查或修订未完成事项，复用仍有效的查询。                                 |
| 达到工具上限       | 受控低预算档只允许一次渠道查询，随后在商品 SQL 之前停止，保留已验证渠道汇总。                |

在仓库根运行 Agent 受控用例。

```bash
uv run --locked pytest apps/agent/tests/test_run_autonomy.py
```

真实 Retail 专项使用 [第 15 课专用库配置](lesson-15-agent-run.md#验证入口)。浏览器专项先按 [Web 测试说明](../apps/web/README.md)为专用库加载 teaching fixture。

```bash
uv run --locked pytest apps/agent/tests/test_agent_run_integration.py
pnpm test:e2e -F web -- analysis-composer.spec.ts
```
