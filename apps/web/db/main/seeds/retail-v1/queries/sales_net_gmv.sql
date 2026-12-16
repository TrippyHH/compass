-- 指标：sales.net_gmv（现金流净 GMV，单位：人民币分）
-- 粒度：支付正项与成功退款负项分别按各自 attempted_at 左闭右开筛选后 UNION ALL，禁止支付与退款直接联结扇出
WITH _in AS (
  SELECT $1::jsonb AS p, $2::jsonb AS a
),
_cfg AS (
  SELECT
    (p->>'start')::date AS d_start,
    (p->>'end')::date AS d_end,
    COALESCE(NULLIF(p->>'timezone', ''), 'Asia/Shanghai') AS tz,
    (p->>'as_of')::timestamptz AS k_at,
    COALESCE(NULLIF(p->>'group_by', ''), 'total') AS grp,
    COALESCE(p->'filters', '{}'::jsonb) AS f,
    (a->>'retail_tenant_id')::smallint AS tid,
    (((p->>'start')::date::timestamp) AT TIME ZONE COALESCE(NULLIF(p->>'timezone', ''), 'Asia/Shanghai')) AS ts_start,
    (((p->>'end')::date::timestamp) AT TIME ZONE COALESCE(NULLIF(p->>'timezone', ''), 'Asia/Shanghai')) AS ts_end
  FROM _in
),
_rel AS (
  -- 数据版本由 Agent 受管连接按表级权限预检后注入 $2::jsonb，避免受限角色直接读取 dataset_release 触发权限拒绝
  SELECT COALESCE(NULLIF(a->>'data_release', ''), 'unknown') AS release_id
  FROM _in
),
_wm AS (
  SELECT w.complete_through
  FROM retail_course.source_watermark w
  CROSS JOIN _cfg c
  WHERE w.tenant_id = c.tid AND w.source_system = 'OMS' AND w.observed_at <= c.k_at
  ORDER BY w.observed_at DESC
  LIMIT 1
),
_gate AS (
  SELECT
    CASE
      WHEN NOT EXISTS (SELECT 1 FROM _wm) THEN 'COVERAGE_UNKNOWN'
      WHEN (SELECT complete_through FROM _wm) < (SELECT ts_end FROM _cfg) THEN 'SOURCE_DELAYED'
      ELSE 'OK'
    END AS gate_status,
    (SELECT complete_through FROM _wm) AS complete_through
),
_cash AS (
  -- 分支一：本期成功支付正项
  SELECT
    pay.tenant_id,
    pay.order_id,
    pay.region_id,
    (pay.attempted_at AT TIME ZONE c.tz)::date AS biz_day,
    pay.amount_cent::bigint AS signed_cent,
    pay.amount_cent::bigint AS paid_cent,
    0::bigint AS refund_cent
  FROM retail_course.payment pay
  CROSS JOIN _cfg c
  WHERE pay.tenant_id = c.tid
    AND pay.status = 'SUCCEEDED'
    AND pay.attempted_at >= c.ts_start
    AND pay.attempted_at < c.ts_end
    AND pay.available_at <= c.k_at
  UNION ALL
  -- 分支二：本期成功退款负项（单独校验原支付成功，原订单允许在上期）
  SELECT
    rf.tenant_id,
    rf.order_id,
    rf.region_id,
    (rf.attempted_at AT TIME ZONE c.tz)::date AS biz_day,
    (-rf.amount_cent)::bigint AS signed_cent,
    0::bigint AS paid_cent,
    rf.amount_cent::bigint AS refund_cent
  FROM retail_course.refund rf
  JOIN retail_course.payment orig_pay
    ON orig_pay.tenant_id = rf.tenant_id
   AND orig_pay.payment_id = rf.payment_id
   AND orig_pay.order_id = rf.order_id
   AND orig_pay.region_id = rf.region_id
   AND orig_pay.status = 'SUCCEEDED'
   AND orig_pay.available_at <= (SELECT k_at FROM _cfg)
  CROSS JOIN _cfg c
  WHERE rf.tenant_id = c.tid
    AND rf.status = 'SUCCEEDED'
    AND rf.attempted_at >= c.ts_start
    AND rf.attempted_at < c.ts_end
    AND rf.available_at <= c.k_at
),
_base AS (
  SELECT
    cf.signed_cent,
    cf.paid_cent,
    cf.refund_cent,
    cf.biz_day,
    o.channel_id,
    COALESCE(ch.channel_name, '渠道#' || o.channel_id::text) AS channel_name,
    o.region_id,
    COALESCE(g.geo_name, '地区#' || o.region_id::text) AS region_name,
    o.selling_site_id,
    COALESCE(st.site_name, '未归属') AS site_name
  FROM _cash cf
  JOIN retail_course.order_header o
    ON o.tenant_id = cf.tenant_id AND o.order_id = cf.order_id AND o.region_id = cf.region_id
  CROSS JOIN _cfg c
  LEFT JOIN retail_course.channel ch
    ON ch.tenant_id = o.tenant_id AND ch.channel_id = o.channel_id
  LEFT JOIN retail_course.geo_area g
    ON g.tenant_id = o.tenant_id AND g.geo_id = o.region_id
  LEFT JOIN retail_course.site st
    ON st.tenant_id = o.tenant_id AND st.site_id = o.selling_site_id
  WHERE o.available_at <= c.k_at
    AND (
      NOT (c.f ? 'channel_id')
      OR o.channel_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'channel_id') = 'array' THEN c.f->'channel_id' ELSE jsonb_build_array(c.f->'channel_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'region_id')
      OR o.region_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'region_id') = 'array' THEN c.f->'region_id' ELSE jsonb_build_array(c.f->'region_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'site_id')
      OR o.selling_site_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'site_id') = 'array' THEN c.f->'site_id' ELSE jsonb_build_array(c.f->'site_id') END
        ) elem
      )
    )
),
_agg AS (
  SELECT
    CASE c.grp
      WHEN 'day' THEN to_char(b.biz_day, 'YYYY-MM-DD')
      WHEN 'channel' THEN b.channel_id::text
      WHEN 'region' THEN b.region_id::text
      WHEN 'site' THEN COALESCE(b.selling_site_id::text, 'unassigned')
      ELSE 'total'
    END AS group_key,
    CASE c.grp
      WHEN 'day' THEN to_char(b.biz_day, 'YYYY-MM-DD')
      WHEN 'channel' THEN b.channel_name
      WHEN 'region' THEN b.region_name
      WHEN 'site' THEN b.site_name
      ELSE '总计'
    END AS group_label,
    SUM(b.signed_cent)::numeric AS val,
    SUM(b.paid_cent)::numeric AS paid_cent,
    SUM(b.refund_cent)::numeric AS refund_cent
  FROM _base b
  CROSS JOIN _cfg c
  GROUP BY 1, 2
)
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  NULL::numeric AS value,
  g.gate_status AS status,
  'cny_cent'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object('source_system', 'OMS', 'complete_through', g.complete_through) AS meta
FROM _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status <> 'OK'
UNION ALL
SELECT
  a.group_key,
  a.group_label,
  a.val AS value,
  'OK'::text AS status,
  'cny_cent'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object(
    'source_system', 'OMS',
    'complete_through', g.complete_through,
    'paid_cent', a.paid_cent::text,
    'refund_cent', a.refund_cent::text
  ) AS meta
FROM _agg a CROSS JOIN _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK'
UNION ALL
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  CASE WHEN c.grp = 'total' THEN 0::numeric ELSE NULL::numeric END AS value,
  CASE WHEN c.grp = 'total' THEN 'OK'::text ELSE 'NO_FACTS'::text END AS status,
  'cny_cent'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object('source_system', 'OMS', 'complete_through', g.complete_through, 'paid_cent', '0', 'refund_cent', '0') AS meta
FROM _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK' AND NOT EXISTS (SELECT 1 FROM _agg)
ORDER BY 1;
