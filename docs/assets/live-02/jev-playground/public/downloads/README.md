# 决策 API 四家对照示例

核验日期：2026-10-26。Python 3.10+，主调用器只依赖标准库。

## 重要说明

- 真实官方端点、可执行请求；本次没有鉴权实测。
- `*.response.illustrative.json` 均是人工结构示例，不是 API 结果。
- Microsoft 的完整机器可读 Schema 未找到；参考 HTML 中的证据边界。
- 默认 dry-run；必须加 `--execute` 才联网、产生费用。调用器不自动重试。
- 不要把真实 Key 写入代码或 Git；命令行填写密钥时注意终端历史安全。
- 实际数据会保存在 runs/ 下；请脱敏并保护目录，避免将其提交到仓库。

## 快速验证

```bash
cd examples
python3 -m unittest -v test_examples.py
python3 decision_compare.py --provider all
```

## 真正发起请求

使用安全的方式在环境中注入各自凭证：
`TYPESAFE_API_KEY`、`OPENAI_API_KEY`、`PERPLEXITY_API_KEY`。
微软设置 `FOUNDRY_RESOURCE_ENDPOINT`（资源根端点）、`DEPLOYMENT_NAME`，
并设置 `AZURE_API_KEY` 或 `AZURE_ENTRA_TOKEN`（后者优先）。

```bash
python3 decision_compare.py --provider jev --execute
python3 decision_compare.py --provider openai --execute
python3 decision_compare.py --provider microsoft --execute
python3 decision_compare.py --provider perplexity --execute
# 四家分别调用，共四次付费请求：
python3 decision_compare.py --provider all --execute
# Flash 对比：
python3 decision_compare.py --provider perplexity --model pplx-decider-flash-v1.2 --execute
```

每次保存 request.json、response.body、metadata.json；成功时还保存 normalized.json。
返回 model 不一定是解析后的模型版本，尤其 Perplexity 会回显请求字符串。

## cURL

四份 `*.curl.sh` 是自包含脚本：写请求 JSON，再发送请求。
使用支持 `--fail-with-body` 的 cURL。微软脚本会用 DEPLOYMENT_NAME 替换模板值。
HTTP 错误时脚本返回非零；仍可打开已保存的 `*.response.body` 排查。

## 图片

fixture.png 是人工创建的 640×480 PNG 色块测试夹具。

```bash
python3 make_image_requests.py
python3 decision_compare.py --provider openai --request openai.image.request.json --execute
python3 decision_compare.py --provider perplexity --request perplexity.image.request.json --execute
```

Jev 图片需要 `TypeSafe-Danger-Zone-Images: true`，请使用 HTML 中的专用 cURL。
主调用器没有自动开启实验 Header，不要直接用默认调用器发送 Jev 图片请求。
Microsoft-Decision-1 当前模型仅文本，不给它发送图片。

## OpenAI 工具轨迹示例

```bash
python3 decision_compare.py --provider openai --request openai.tools.request.json --execute
```

工具调用及输出是评分输入，不会在 Decisions API 中重新执行。

## 文件用途

- `*.request.json`：四家相同工单的请求。
- `*.response.illustrative.json`：人工响应示例。
- `*.ts`：HTML 里的类型参考，依赖 common.ts 概念定义；不是官方 SDK，也不是可独立编译的生产包。
- `decision_compare.py`：真实请求、脱敏鉴权、原始响应留存及保守解析。
- `test_examples.py`：离线测试；没有实际网络请求。
- `make_image_requests.py`：读取夹具，生成完整 base64 请求。

所有性能、概率和账单结论必须来自你自己的实测，不能从 illustrative 文件推断。
