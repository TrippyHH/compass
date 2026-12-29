-- 只读基准，金额统一存分。每份事实先独立汇总，避免多次支付、退货和入库分录互相放大。
WITH pay AS (
  SELECT tenant_id, order_id, region_id, attempted_at, amount_cent
  FROM payment WHERE tenant_id = 101 AND status = 'SUCCEEDED'
    AND available_at <= '2026-04-01' AND attempted_at >= '2025-06-01' AND attempted_at < '2026-01-01'
), paid AS (
  SELECT order_id, sum(amount_cent) amount FROM pay GROUP BY order_id
), refunds AS (
  SELECT order_id, sum(amount_cent) amount FROM refund
  WHERE tenant_id = 101 AND status = 'SUCCEEDED' AND available_at <= '2026-04-01' GROUP BY order_id
), orders AS (
  SELECT order_id, channel_id, region_id, order_date, customer_id, ordered_at,
         gross_cent, discount_cent, selling_site_id
  FROM order_header WHERE tenant_id = 101 AND available_at <= '2026-04-01'
), products AS (
  SELECT sku_id, category_name FROM sku JOIN spu USING(tenant_id, spu_id)
  JOIN category USING(tenant_id, category_id) WHERE tenant_id = 101
), cash AS (
  SELECT extract(month FROM attempted_at)::int m, channel_name,
         sum(p.amount_cent) amount, count(DISTINCT p.order_id) n
  FROM pay p JOIN orders o USING(order_id) JOIN channel c USING(tenant_id, channel_id)
  GROUP BY 1, 2
), segments AS ( -- 商品侧按下单明细取净额，与支付分开，避免分期导致订单行重复。
  SELECT extract(month FROM order_date)::int m, channel_name, category_name, sum(net_cent) amount
  FROM order_line l JOIN products USING(sku_id) JOIN orders o USING(order_id, channel_id)
  JOIN channel USING(tenant_id, channel_id)
  WHERE l.tenant_id = 101 AND o.order_date >= '2025-07-01' AND o.order_date < '2025-09-01'
  GROUP BY 1, 2, 3
), cohort AS (
  SELECT extract(month FROM order_date)::int m, channel_name, sum(paid.amount) amount,
         coalesce(sum(r.amount),0) refunded
  FROM orders JOIN paid USING(order_id) LEFT JOIN refunds r USING(order_id)
  JOIN channel c USING(channel_id) WHERE c.tenant_id=101 AND order_date >= '2025-06-01'
    AND order_date < '2025-10-01' GROUP BY 1, 2
), ledger AS (
  SELECT order_unit_id, recognized_at, amount_cent rev, 0 cost, 0 deliveries, 0 delivery_cost
  FROM revenue_entry WHERE tenant_id=101 AND available_at <= '2026-04-01'
  UNION ALL
  SELECT order_unit_id, recognized_at, 0, amount_cent, (entry_type='DELIVERY')::int,
         CASE WHEN entry_type='DELIVERY' THEN amount_cent ELSE 0 END
  FROM cost_entry WHERE tenant_id=101 AND available_at <= '2026-04-01'
), margin AS (
  SELECT extract(month FROM recognized_at)::int m, category_name, sum(rev) rev, sum(cost) cost,
         sum(deliveries) units, sum(delivery_cost) delivered
  FROM ledger JOIN order_unit u USING(order_unit_id) JOIN products USING(sku_id)
  WHERE u.tenant_id=101 AND recognized_at >= '2025-07-01' AND recognized_at < '2025-12-01'
    AND extract(month FROM recognized_at) <> 9 GROUP BY 1, 2
), stores AS (
  SELECT extract(year FROM recognized_at)::int yr, site_id, opened_on, sum(r.amount_cent) rev
  FROM revenue_entry r JOIN order_unit USING(tenant_id, order_unit_id)
  JOIN orders USING(order_id) JOIN site s ON s.tenant_id=r.tenant_id AND site_id=selling_site_id
  WHERE r.tenant_id=101 AND s.region_id=1 AND site_type IN ('STORE','OUTLET')
    AND recognized_at >= '2023-01-01' AND recognized_at < '2025-01-01'
  GROUP BY 1,2,3
), assignment AS (
  SELECT experiment_id, variant, unit_id, assigned_at, order_id, amount
  FROM experiment_assignment a LEFT JOIN (orders JOIN paid USING(order_id)) o
    ON a.unit_id=o.customer_id AND o.ordered_at>=assigned_at
    AND o.ordered_at<assigned_at + interval '7 days'
  WHERE a.tenant_id=101
), guardrails AS (
  SELECT experiment_id, variant, count(DISTINCT unit_id) assigned,
         count(DISTINCT unit_id) FILTER (WHERE amount IS NOT NULL) buyers, sum(amount) paid,
         sum(CASE WHEN amount IS NOT NULL THEN (SELECT sum(amount_cent) FROM refund r WHERE r.tenant_id=101 AND r.status='SUCCEEDED'
              AND r.order_id=a.order_id AND attempted_at<assigned_at + interval '30 days') END) refunded
  FROM assignment a GROUP BY 1, 2
), documents AS (
  SELECT asset_path, content FROM course_asset WHERE asset_path IN
    ('scenarios/promotion-plan.md','scenarios/source-delay.md','scenarios/source-recovery.md',
     'scenarios/store-opening.md','scenarios/returns-sop.md')
), stock AS (
  SELECT outcome, attempted_at::date d, count(*) n FROM stock_allocation_attempt
  WHERE tenant_id=101 AND site_id=7 AND sku_id=435 AND attempted_at>='2025-09-01'
    AND attempted_at<'2025-10-01' GROUP BY 1,2
), restock AS (
  SELECT doc_type, from_site_id, created_at::date placed, planned_at::date expected,
         notified_at::date notified, revised_due_at::date revised, r.reason_code, sum(quantity) qty
  FROM inventory_document d JOIN inventory_document_line USING(tenant_id, inventory_doc_id)
  LEFT JOIN procurement_revision r USING(tenant_id, inventory_doc_line_id)
  WHERE d.tenant_id=101 AND to_site_id=7 AND sku_id=435
    AND planned_at>='2025-09-01' AND planned_at<'2025-10-01' GROUP BY 1,2,3,4,5,6,7
), cash_refunds AS (
  SELECT extract(month FROM attempted_at)::int m, extract(month FROM order_date)::int origin,
         sum(amount_cent) amount FROM refund r JOIN orders o USING(order_id)
  WHERE r.tenant_id=101 AND status='SUCCEEDED' AND attempted_at>='2025-07-01'
    AND attempted_at<'2025-09-01' GROUP BY 1,2
), discounts AS (
  SELECT extract(month FROM order_date)::int m, sum(discount_cent) discount, sum(gross_cent) gross
  FROM orders WHERE order_date>='2025-10-01' AND order_date<'2025-12-01' GROUP BY 1
), east AS (
  SELECT extract(month FROM recognized_at)::int m, sum(amount_cent) rev FROM revenue_entry
  WHERE tenant_id=101 AND region_id=1 AND recognized_at>='2025-10-01'
    AND recognized_at<'2025-12-01' GROUP BY 1
), visible AS (
  SELECT observed_at::date cutoff, status,
         (SELECT count(*) FROM order_header WHERE tenant_id=101 AND order_date='2025-09-28'
          AND available_at<=observed_at) orders,
         (SELECT sum(amount_cent) FROM revenue_entry WHERE tenant_id=101 AND recognized_at>='2025-09-01'
          AND recognized_at<'2025-10-01' AND available_at<=observed_at) rev
  FROM source_watermark WHERE tenant_id=101 AND source_system='OMS'
    AND observed_at IN ('2025-09-29','2025-09-30','2025-10-02')
)
SELECT jsonb_build_object(
  'count', (SELECT count(*) FROM orders),
  'dictionary', (SELECT jsonb_object_agg(name, split_part(split_part(content,
                  '## core.' || name || E'\n\n',2), E'\n',1))
                FROM course_asset CROSS JOIN unnest(array['payment','refund','revenue_entry','cost_entry']) name
                WHERE asset_path='dictionary.md'),
  'lookup', (SELECT jsonb_build_object('gmv',sum(amount_cent),'n',count(DISTINCT order_id)) FROM pay
             WHERE region_id=1 AND attempted_at>='2025-09-01' AND attempted_at<'2025-10-01'),
  'monthly', (SELECT jsonb_agg(c ORDER BY m,channel_name) FROM cash c),
  'coat', (SELECT jsonb_agg(c ORDER BY m,category_name) FROM segments c
           WHERE channel_name='微信小程序'),
  'cohort', (SELECT jsonb_agg(c ORDER BY m,channel_name) FROM cohort c),
  'refund', (SELECT jsonb_agg(r ORDER BY m,origin) FROM cash_refunds r),
  'margin', (SELECT jsonb_agg(c ORDER BY m,category_name) FROM margin c),
  'ledger', (SELECT jsonb_object_agg(m, total) FROM
      (SELECT extract(month FROM recognized_at)::int m,sum(rev-cost) total
       FROM ledger WHERE recognized_at>='2025-07-01' AND recognized_at<'2025-12-01' GROUP BY 1) t),
  'stores', (SELECT jsonb_agg(s ORDER BY yr,site_id) FROM stores s),
  'experiments', (SELECT jsonb_agg(g ORDER BY experiment_id,variant) FROM guardrails g),
  'documents', (SELECT jsonb_object_agg(asset_path,content) FROM documents),
  'stock', (SELECT jsonb_agg(s ORDER BY d,outcome) FROM stock s),
  'restock', (SELECT jsonb_agg(r ORDER BY expected,qty) FROM restock r),
  'discount', (SELECT jsonb_agg(d ORDER BY m) FROM discounts d),
  'east', (SELECT jsonb_agg(e ORDER BY m) FROM east e),
  'watermark', (SELECT jsonb_agg(v ORDER BY cutoff) FROM visible v),
  'campaign', (SELECT jsonb_object_agg(channel_name,campaign_code) FROM campaign
               JOIN channel ON channel_id=target_channel_id AND campaign.tenant_id=channel.tenant_id
               WHERE campaign.tenant_id=101 AND starts_at>='2025-11-01' AND ends_at<='2026-01-01'),
  'intervention',(SELECT outcome_definition FROM intervention_definition WHERE tenant_id=101
                  AND intervention_id='PRICE_2025_SOFTSHELL')
);
