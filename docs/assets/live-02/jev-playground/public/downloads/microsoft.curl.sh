set -eu
: "${AZURE_API_KEY:?请先在环境变量中设置 API Key}"
: "${FOUNDRY_RESOURCE_ENDPOINT:?请设置资源根端点，不是项目端点}"
: "${DEPLOYMENT_NAME:?请设置已部署的模型名称}"
cat > microsoft.request.json <<'JSON'
{
  "model": "YOUR_DEPLOYMENT_NAME",
  "state": {
    "ticket_id": "T-20261026-001",
    "message": "同一笔订单被扣了两次款。我已经联系三次了，今天还没解决。",
    "order": {
      "id": "O-10086",
      "currency": "CNY",
      "amount": 299,
      "payment_records": [
        {
          "transaction_id": "TX-1",
          "status": "captured",
          "amount": 299
        },
        {
          "transaction_id": "TX-2",
          "status": "captured",
          "amount": 299
        }
      ]
    },
    "customer_contact_count": 3
  },
  "questions": {
    "billing_related": {
      "type": "noul",
      "instructions": "这张工单是否涉及支付、扣款、账单或退款问题？",
      "criteria": {
        "true": "涉及支付、扣款、账单或退款。",
        "false": "仅涉及产品功能、使用方法或账号登录，不涉及资金。"
      }
    },
    "team": {
      "type": "choice",
      "instructions": "根据主要问题，选择最应该负责处理的团队。",
      "criteria": {
        "billing": "支付、重复扣款、账单和退款问题。",
        "technical": "软件缺陷、系统报错和服务中断。",
        "support": "产品使用方法、一般咨询和账号协助。"
      }
    },
    "urgency": {
      "type": "score",
      "instructions": "按照以下有序标准评估处理优先级。",
      "criteria": [
        "一般咨询，可按正常队列处理。",
        "重复联系或已造成经济影响，需要优先处理。",
        "服务全面中断或存在明确安全风险，需要立即处理。"
      ]
    }
  }
}
JSON
python3 - <<'PY'
import json, os
p="microsoft.request.json"
with open(p, encoding="utf-8") as f: body=json.load(f)
body["model"]=os.environ["DEPLOYMENT_NAME"]
with open(p,"w",encoding="utf-8") as f: json.dump(body,f,ensure_ascii=False)
PY

curl --silent --show-error --fail-with-body --connect-timeout 10 --max-time 90 \
  --request POST "${FOUNDRY_RESOURCE_ENDPOINT%/}/providers/microsoft/v1/systemone" \
  --header "api-key: $AZURE_API_KEY" \
  --header 'Content-Type: application/json' \
  --data-binary @microsoft.request.json \
  --dump-header microsoft.response.headers \
  --output microsoft.response.body

cat microsoft.response.body
