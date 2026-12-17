set -eu
: "${OPENAI_API_KEY:?请先在环境变量中设置 API Key}"
cat > openai.request.json <<'JSON'
{
  "model": "gpt-6-luna",
  "input": [
    {
      "role": "user",
      "content": [
        {
          "type": "input_json",
          "data": {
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
          }
        }
      ]
    }
  ],
  "questions": [
    {
      "type": "predicate",
      "name": "billing_related",
      "instructions": "这张工单是否涉及支付、扣款、账单或退款问题？ 是：涉及支付、扣款、账单或退款。 否：仅涉及产品功能、使用方法或账号登录，不涉及资金。"
    },
    {
      "type": "choice",
      "name": "team",
      "instructions": "根据主要问题，选择最应该负责处理的团队。",
      "choices": [
        {
          "value": "billing",
          "description": "支付、重复扣款、账单和退款问题。"
        },
        {
          "value": "technical",
          "description": "软件缺陷、系统报错和服务中断。"
        },
        {
          "value": "support",
          "description": "产品使用方法、一般咨询和账号协助。"
        }
      ]
    },
    {
      "type": "score",
      "name": "urgency",
      "instructions": "按照以下有序标准评估处理优先级。",
      "levels": [
        {
          "label": "L0",
          "description": "一般咨询，可按正常队列处理。"
        },
        {
          "label": "L1",
          "description": "重复联系或已造成经济影响，需要优先处理。"
        },
        {
          "label": "L2",
          "description": "服务全面中断或存在明确安全风险，需要立即处理。"
        }
      ]
    }
  ]
}
JSON

curl --silent --show-error --fail-with-body --connect-timeout 10 --max-time 90 \
  --request POST "https://api.openai.com/v1/decisions" \
  --header "Authorization: Bearer $OPENAI_API_KEY" \
  --header 'Content-Type: application/json' \
  --data-binary @openai.request.json \
  --dump-header openai.response.headers \
  --output openai.response.body

cat openai.response.body
