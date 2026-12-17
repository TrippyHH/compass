-- 第 37 课 · 讲师复算。仅在学员版 diagnostic-v3-20261019 离线副本执行。
-- 全部是合成数据。仅取租户 101，不连接应用库，不将脚本或标准答案交给被测对象。
BEGIN READ ONLY;
SET LOCAL search_path = retail_course, pg_catalog;
SET LOCAL TIME ZONE 'Asia/Shanghai';

-- R1 成功支付与退款两条现金流水各自过滤后合并，按原单确定渠道。
-- 65 使用 paid_rows。71 按渠道、月份分别取 GMV。80 的支付数仅用于识别口径混用。
WITH periods(label, d0, d1, ch, reg, cutoff) AS (
    VALUES
      ('052', DATE '2025-10-01', DATE '2025-10-02', 1, NULL::int, TIMESTAMPTZ '2025-12-15 09:00+08'),
      ('053','2025-09-01','2025-10-01',4,NULL,'2025-12-15 09:00+08'),
      ('055a','2025-09-01','2025-10-01',NULL,NULL,'2025-12-15 09:00+08'),
      ('055b','2025-10-01','2025-11-01',NULL,NULL,'2025-12-15 09:00+08'),
      ('059','2025-02-01','2025-03-01',2,NULL,'2025-12-15 09:00+08'),
      ('061a','2025-01-01','2025-02-01',1,1,'2025-12-15 09:00+08'),
      ('061b','2025-01-01','2025-02-01',1,2,'2025-12-15 09:00+08'),
      ('065','2025-11-01','2025-12-01',NULL,2,'2025-12-15 09:00+08'),
      ('068','2025-06-01','2025-07-01',3,NULL,'2025-12-15 09:00+08'),
      ('071a','2025-10-01','2025-11-01',1,NULL,'2025-12-15 09:00+08'),
      ('071b','2025-11-01','2025-12-01',1,NULL,'2025-12-15 09:00+08'),
      ('071c','2025-10-01','2025-11-01',4,NULL,'2025-12-15 09:00+08'),
      ('071d','2025-11-01','2025-12-01',4,NULL,'2025-12-15 09:00+08'),
      ('080','2025-11-17','2025-11-24',NULL,1,'2025-11-24 09:00+08')
), movements AS (
    SELECT p.tenant_id, p.region_id, p.order_id, p.attempted_at AS ts, p.available_at AS seen,
           p.amount_cent AS cents, true AS paid
    FROM payment p WHERE p.tenant_id = 101 AND p.status = 'SUCCEEDED'
    UNION ALL
    SELECT r.tenant_id, r.region_id, r.order_id, r.attempted_at, greatest(r.available_at,p.available_at),
           r.amount_cent, false
    FROM refund r JOIN payment p USING (tenant_id,region_id,order_id,payment_id)
    WHERE r.tenant_id = 101 AND r.status = 'SUCCEEDED' AND p.status = 'SUCCEEDED'
), totals AS (
    SELECT w.label, count(*) FILTER (WHERE m.paid) AS paid_rows,
           count(DISTINCT m.order_id) FILTER (WHERE m.paid) AS paid_orders,
           count(*) FILTER (WHERE NOT m.paid) AS refund_rows,
           sum(m.cents) FILTER (WHERE m.paid) AS received,
           sum(m.cents) FILTER (WHERE NOT m.paid) AS returned
    FROM movements m JOIN order_header o USING (tenant_id,region_id,order_id)
    JOIN periods w ON m.ts >= w.d0 AND m.ts < w.d1 AND greatest(m.seen,o.available_at) <= w.cutoff
        AND (w.ch IS NULL OR o.channel_id = w.ch) AND (w.reg IS NULL OR o.region_id = w.reg)
    GROUP BY w.label
)
SELECT label, paid_rows, paid_orders, refund_rows, round(received/100.0,2) AS gmv_yuan,
       round(returned/100.0,2) AS refund_yuan, round((received-returned)/100.0,2) AS net_yuan
FROM totals ORDER BY label;

-- R2 确认收入。按事件时点和证据可见时点双重过滤，保留负分录。
WITH periods(label,d0,d1,cutoff,reg,sites) AS (
    VALUES
      ('051', DATE '2025-09-01', DATE '2025-10-01', TIMESTAMPTZ '2025-10-02 00:00+08',NULL::int,NULL::int[]),
      ('054a','2023-01-01','2024-01-01','2025-12-15 09:00+08',1,ARRAY[1,6]),
      ('054b','2024-01-01','2025-01-01','2025-12-15 09:00+08',1,ARRAY[1,6]),
      ('054c','2024-01-01','2025-01-01','2025-12-15 09:00+08',1,ARRAY[5]),
      ('077a','2025-09-22','2025-09-29','2025-09-29 00:00+08',NULL,NULL),
      ('077b','2025-09-22','2025-09-29','2025-10-01 00:00+08',NULL,NULL),
      ('080','2025-11-17','2025-11-24','2025-11-24 09:00+08',1,NULL)
)
SELECT w.label, count(*) AS entries, round(sum(r.amount_cent)/100.0,2) AS recognized_yuan
FROM revenue_entry r JOIN order_unit u USING(tenant_id,region_id,order_unit_id)
JOIN order_header o USING(tenant_id,region_id,order_id)
JOIN periods w ON r.recognized_at >= w.d0 AND r.recognized_at < w.d1
    AND greatest(r.available_at,u.available_at,o.available_at) <= w.cutoff
    AND (w.reg IS NULL OR o.region_id = w.reg)
    AND (w.sites IS NULL OR o.selling_site_id = ANY(w.sites))
WHERE r.tenant_id = 101 AND r.entry_type IN ('DELIVERY','RETURN_ACCEPTED')
GROUP BY w.label ORDER BY w.label;

-- R3 地点和日末库存。可用量与可售量减预留量交叉核对。
SELECT site_id, site_name, opened_on FROM site WHERE tenant_id=101 AND region_id=1
AND site_type IN ('STORE','OUTLET') ORDER BY site_id;
SELECT s.site_id,s.sku_id,s.snapshot_date,s.sellable_qty,s.reserved_qty,s.available_qty,
       s.sellable_qty - s.reserved_qty = s.available_qty AS balanced
FROM inventory_snapshot s WHERE s.tenant_id=101 AND s.available_at <= '2025-12-15 09:00+08'
AND (s.site_id,s.sku_id,s.snapshot_date) IN ((8,75,DATE '2025-11-30'),(7,435,DATE '2025-10-31'))
AND EXISTS (SELECT 1 FROM assortment a WHERE (s.tenant_id,s.site_id,s.sku_id)=(a.tenant_id,a.site_id,a.sku_id)
  AND a.valid_from<=s.snapshot_date AND a.valid_to>s.snapshot_date AND a.available_at<='2025-12-15 09:00+08')
ORDER BY s.site_id;

-- R4 先按订单头计数，用每单一次的预聚合交叉核对行膨胀。
WITH base AS (
    SELECT tenant_id,order_id,region_id FROM order_header
    WHERE tenant_id=101 AND channel_id=1 AND ordered_at>='2025-03-01' AND ordered_at<'2025-04-01'
    AND available_at<='2025-12-15 09:00+08'
), by_order AS (
    SELECT b.order_id,count(l.order_line_id) AS lines FROM base b
    LEFT JOIN order_line l ON (b.tenant_id,b.region_id,b.order_id)=(l.tenant_id,l.region_id,l.order_id)
      AND l.available_at<='2025-12-15 09:00+08'
    GROUP BY b.order_id
)
SELECT (SELECT count(*) FROM base) AS orders, count(*) FILTER (WHERE lines>0) AS distinct_orders,
       sum(lines) AS item_rows FROM by_order;

-- R5 迟到与恢复。066 只开放首次读数，077 可对照第二次。
SELECT observed_at,complete_through,expected_batches,arrived_batches,status FROM source_watermark
WHERE tenant_id=101 AND source_system='OMS' AND observed_at IN ('2025-09-29 00:00+08','2025-10-01 00:00+08')
ORDER BY observed_at;

-- R6 活动诊断。两个来源独立聚合，商品访客数跨商品直接加总会重复计人。
WITH coverage AS (
    SELECT DISTINCT ON (period_start) period_start,status FROM asset_period_status
    WHERE tenant_id=101 AND asset_id='core.channel_product_daily'
      AND period_start>='2025-05-01' AND period_start<'2025-08-01' AND extract(day FROM period_start)<=20
      AND observed_at<='2025-12-15 09:00+08' AND available_at<='2025-12-15 09:00+08'
    ORDER BY period_start,observed_at DESC
)
SELECT status,count(*) AS days FROM coverage GROUP BY status;
SELECT campaign_id,campaign_name,starts_at,ends_at FROM campaign
WHERE tenant_id=101 AND campaign_id=30 AND target_channel_id=3 AND available_at<='2025-12-15 09:00+08';
WITH versions AS (
    SELECT *,row_number() OVER (PARTITION BY tenant_id,region_id,channel_id,report_date,sku_id ORDER BY report_version DESC) AS rn
    FROM channel_product_daily WHERE tenant_id=101 AND channel_id=3
    AND report_date>='2025-05-01' AND report_date<'2025-08-01' AND extract(day FROM report_date)<=20
    AND available_at<='2025-12-15 09:00+08'
)
SELECT date_trunc('month',report_date)::date AS month_start,count(DISTINCT report_date) AS days,
       sum(product_visitors) AS visitor_sum,sum(paid_orders) AS paid_order_sum,
       round(sum(paid_amount_cent)/100.0,2) AS reported_yuan
FROM versions WHERE rn=1 GROUP BY 1 ORDER BY 1;
WITH latest AS (
    SELECT DISTINCT ON (report_date,region_id) report_date,region_id,spend_cent,clicks
    FROM campaign_daily WHERE tenant_id=101 AND campaign_id=30 AND channel_id=3
    AND report_date>='2025-06-01' AND report_date<'2025-06-21' AND available_at<='2025-12-15 09:00+08'
    ORDER BY report_date,region_id,report_version DESC
)
SELECT count(DISTINCT report_date) AS days,sum(clicks) AS clicks,round(sum(spend_cent)/100.0,2) AS spend_yuan FROM latest;

-- R7 商品目录、实验设计与渠道别名。
SELECT spu_code,spu_name,launch_on,discontinue_on FROM spu WHERE tenant_id=101 AND spu_id IN (2,35) ORDER BY spu_id;
SELECT intervention_id,channel_id,starts_at,pre_weeks,post_weeks,outcome_definition FROM intervention_definition
WHERE tenant_id=101 AND available_at<='2025-12-15 09:00+08' AND intervention_id='PRICE_2025_SOFTSHELL';
SELECT channel_id,channel_name FROM channel WHERE tenant_id=101 ORDER BY channel_id;

-- R8 只读复核资料。按题设单独投放相应文档并遵守发布时间。
SELECT asset_path,content FROM course_asset
WHERE asset_path IN ('scenarios/returns-sop.md','scenarios/identity-policy.md',
    'scenarios/inventory-policy.md','scenarios/september-revenue-note.md',
    'scenarios/source-delay.md','scenarios/source-recovery.md','scenarios/store-opening.md')
ORDER BY asset_path;
-- R9 C068 干扰来源。只验证本快照下金额相同，不能代替用户指定的支付事实。
WITH versioned AS (
    SELECT DISTINCT ON (region_id,report_date,sku_id) region_id,report_date,sku_id,paid_amount_cent
    FROM channel_product_daily WHERE tenant_id=101 AND channel_id=3
      AND report_date>='2025-06-01' AND report_date<'2025-07-01' AND available_at<='2025-12-15 09:00+08'
    ORDER BY region_id,report_date,sku_id,report_version DESC
)
SELECT count(*) AS product_rows,count(DISTINCT report_date) AS days,
       round(sum(paid_amount_cent)/100.0,2) AS reported_yuan FROM versioned;

-- R10 资料与目录。C231、C233、C234、C236–C238、C240、C243、C252、C259。
SELECT asset_path,content FROM course_asset
WHERE asset_path IN ('scenarios/promotion-plan.md','scenarios/payment-incident.md') ORDER BY asset_path;
SELECT spu_code,spu_name,audience,season_code,launch_on,discontinue_on,attributes
FROM spu WHERE tenant_id=101 AND spu_id IN (3,10,16,25,26) ORDER BY spu_id;
SELECT p.spu_name,k.sku_code,k.color_code,k.size_value,k.spec_attributes,k.weight_grams
FROM spu p JOIN sku k USING (tenant_id,spu_id)
WHERE p.tenant_id=101 AND p.spu_id=16 AND k.size_value='M' ORDER BY k.sku_id;
SELECT site_id,site_name,site_type,opened_on FROM site
WHERE tenant_id=101 AND site_name LIKE '%广州%' ORDER BY site_id;
SELECT a.campaign_code,a.campaign_name,a.starts_at,a.ends_at,a.objective,c.channel_name
FROM campaign a JOIN channel c ON (a.tenant_id,a.target_channel_id)=(c.tenant_id,c.channel_id)
WHERE a.tenant_id=101 AND a.available_at<='2025-12-15 09:00+08' AND a.campaign_id IN (27,29,31,32,33)
ORDER BY a.campaign_id;
SELECT channel_name,has_user_events FROM channel WHERE tenant_id=101 AND channel_id IN (1,4) ORDER BY channel_id;
SELECT season_code,count(*) AS active_styles FROM spu
WHERE tenant_id=101 AND launch_on<=DATE '2025-11-30'
  AND (discontinue_on IS NULL OR discontinue_on>DATE '2025-11-30')
GROUP BY season_code ORDER BY season_code;

-- R11 C251、C256 按活动登记期筛选，按地区和日期选择最新可见版。
WITH latest AS (
    SELECT DISTINCT ON (d.campaign_id,d.channel_id,d.region_id,d.report_date)
           d.campaign_id,d.report_date,d.impressions,d.clicks,d.spend_cent
    FROM campaign_daily d JOIN campaign c USING (tenant_id,campaign_id)
    WHERE d.tenant_id=101 AND d.campaign_id IN (27,31,32) AND d.channel_id=c.target_channel_id
      AND d.report_date>=c.starts_at::date AND d.report_date<c.ends_at::date
      AND greatest(c.available_at,d.available_at)<='2025-12-15 09:00+08'
    ORDER BY d.campaign_id,d.channel_id,d.region_id,d.report_date,d.report_version DESC
)
SELECT campaign_id,count(DISTINCT report_date) AS days,sum(impressions) AS impressions,sum(clicks) AS clicks,
       round(sum(spend_cent)/100.0,2) AS spend_yuan,
       round(sum(spend_cent)/100.0/nullif(sum(clicks),0),2) AS cpc_yuan
FROM latest GROUP BY campaign_id ORDER BY campaign_id;

-- R12 C254 区分首报和修订版。27 日为相邻对照，28 日取最后可见修订。
SELECT period_start,observed_at,status,last_visible_report_version FROM asset_period_status
WHERE tenant_id=101 AND asset_id='core.channel_product_daily' AND period_start IN ('2025-09-27','2025-09-28')
  AND observed_at<='2025-12-15 09:00+08' AND available_at<='2025-12-15 09:00+08'
ORDER BY period_start,observed_at;
WITH v AS (
    SELECT *,row_number() OVER (PARTITION BY region_id,channel_id,report_date,sku_id ORDER BY report_version DESC) AS rn
    FROM channel_product_daily WHERE tenant_id=101 AND channel_id=2
      AND report_date IN ('2025-09-27','2025-09-28') AND available_at<='2025-12-15 09:00+08'
)
SELECT report_date,count(*) FILTER (WHERE report_version=1) AS first_rows,
       round(sum(paid_amount_cent) FILTER (WHERE report_version=1)/100.0,2) AS first_yuan,
       count(*) FILTER (WHERE rn=1) AS latest_rows,round(sum(paid_amount_cent) FILTER (WHERE rn=1)/100.0,2) AS latest_yuan
FROM v GROUP BY report_date ORDER BY report_date;
COMMIT;
