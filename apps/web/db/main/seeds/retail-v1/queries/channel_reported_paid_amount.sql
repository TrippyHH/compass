-- 指标：channel.reported_paid_amount（最新修订渠道商品日报实付金额，单位：人民币分）
-- 粒度：按自然键 (report_date, channel_id, sku_id, region_id) 取 as_of 内最高 report_version，并要求窗口内每日对账状态为 COMPLETE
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
    (a->>'retail_tenant_id')::smallint AS tid
  FROM _in
),
_rel AS (
  -- 数据版本由 Agent 受管连接按表级权限预检后注入 $2::jsonb，避免受限角色直接读取 dataset_release 触发权限拒绝
  SELECT COALESCE(NULLIF(a->>'data_release', ''), 'unknown') AS release_id
  FROM _in
),
_window_days AS (
  SELECT gs::date AS report_date
  FROM _cfg c
  CROSS JOIN LATERAL generate_series(c.d_start, (c.d_end - INTERVAL '1 day')::date, INTERVAL '1 day') AS gs
),
_day_status AS (
  SELECT
    w.report_date,
    st.status AS period_status
  FROM _window_days w
  CROSS JOIN _cfg c
  LEFT JOIN LATERAL (
    SELECT a.status
    FROM retail_course.asset_period_status a
    WHERE a.tenant_id = c.tid
      AND a.asset_id = 'core.channel_product_daily'
      AND a.period_start = w.report_date
      AND a.available_at <= c.k_at
    ORDER BY a.observed_at DESC
    LIMIT 1
  ) st ON true
),
_gate AS (
  SELECT
    CASE
      WHEN EXISTS (SELECT 1 FROM _day_status WHERE period_status IS NULL) THEN 'COVERAGE_UNKNOWN'
      WHEN EXISTS (SELECT 1 FROM _day_status WHERE period_status <> 'COMPLETE') THEN 'REPORT_INCOMPLETE'
      ELSE 'OK'
    END AS gate_status,
    COALESCE(
      (SELECT jsonb_agg(to_char(report_date, 'YYYY-MM-DD') ORDER BY report_date)
       FROM _day_status WHERE period_status IS DISTINCT FROM 'COMPLETE'),
      '[]'::jsonb
    ) AS incomplete_dates
),
-- 按自然键取截至 as_of 的最高 report_version
_latest AS (
  SELECT DISTINCT ON (d.report_date, d.channel_id, d.sku_id, d.region_id)
    d.report_date,
    d.channel_id,
    d.sku_id,
    d.region_id,
    d.paid_amount_cent,
    d.report_version
  FROM retail_course.channel_product_daily d
  CROSS JOIN _cfg c
  CROSS JOIN _gate g
  WHERE g.gate_status = 'OK'
    AND d.tenant_id = c.tid
    AND d.report_date >= c.d_start
    AND d.report_date < c.d_end
    AND d.available_at <= c.k_at
  ORDER BY d.report_date, d.channel_id, d.sku_id, d.region_id, d.report_version DESC, d.available_at DESC
),
_base AS (
  SELECT
    l.report_date,
    l.channel_id,
    COALESCE(ch.channel_name, '渠道#' || l.channel_id::text) AS channel_name,
    l.region_id,
    COALESCE(geo.geo_name, '地区#' || l.region_id::text) AS region_name,
    l.sku_id,
    COALESCE(sk.sku_code, 'SKU#' || l.sku_id::text) AS sku_label,
    sk.spu_id,
    COALESCE(sp.spu_name, 'SPU#' || sk.spu_id::text) AS spu_label,
    sp.category_id,
    COALESCE(cat.category_name, '品类#' || sp.category_id::text) AS category_label,
    l.paid_amount_cent,
    l.report_version
  FROM _latest l
  JOIN retail_course.sku sk ON sk.tenant_id = (SELECT tid FROM _cfg) AND sk.sku_id = l.sku_id
  JOIN retail_course.spu sp ON sp.tenant_id = sk.tenant_id AND sp.spu_id = sk.spu_id
  LEFT JOIN retail_course.category cat ON cat.tenant_id = sp.tenant_id AND cat.category_id = sp.category_id
  LEFT JOIN retail_course.channel ch ON ch.tenant_id = sk.tenant_id AND ch.channel_id = l.channel_id
  LEFT JOIN retail_course.geo_area geo ON geo.tenant_id = sk.tenant_id AND geo.geo_id = l.region_id
  CROSS JOIN _cfg c
  WHERE (
      NOT (c.f ? 'channel_id')
      OR l.channel_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'channel_id') = 'array' THEN c.f->'channel_id' ELSE jsonb_build_array(c.f->'channel_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'region_id')
      OR l.region_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'region_id') = 'array' THEN c.f->'region_id' ELSE jsonb_build_array(c.f->'region_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'sku_id')
      OR l.sku_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'sku_id') = 'array' THEN c.f->'sku_id' ELSE jsonb_build_array(c.f->'sku_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'spu_id')
      OR sk.spu_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'spu_id') = 'array' THEN c.f->'spu_id' ELSE jsonb_build_array(c.f->'spu_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'category_id')
      OR sp.category_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'category_id') = 'array' THEN c.f->'category_id' ELSE jsonb_build_array(c.f->'category_id') END
        ) elem
      )
    )
),
_agg AS (
  SELECT
    CASE c.grp
      WHEN 'day' THEN to_char(b.report_date, 'YYYY-MM-DD')
      WHEN 'channel' THEN b.channel_id::text
      WHEN 'region' THEN b.region_id::text
      WHEN 'sku' THEN b.sku_id::text
      WHEN 'spu' THEN b.spu_id::text
      WHEN 'category' THEN b.category_id::text
      ELSE 'total'
    END AS group_key,
    CASE c.grp
      WHEN 'day' THEN to_char(b.report_date, 'YYYY-MM-DD')
      WHEN 'channel' THEN b.channel_name
      WHEN 'region' THEN b.region_name
      WHEN 'sku' THEN b.sku_label
      WHEN 'spu' THEN b.spu_label
      WHEN 'category' THEN b.category_label
      ELSE '总计'
    END AS group_label,
    SUM(b.paid_amount_cent)::numeric AS val,
    COUNT(*)::bigint AS row_count,
    ARRAY_AGG(DISTINCT b.report_version ORDER BY b.report_version) AS report_versions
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
  jsonb_build_object('asset_id', 'core.channel_product_daily', 'incomplete_dates', g.incomplete_dates) AS meta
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
    'asset_id', 'core.channel_product_daily',
    'row_count', a.row_count,
    'report_versions', to_jsonb(a.report_versions)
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
  jsonb_build_object('asset_id', 'core.channel_product_daily', 'row_count', 0, 'report_versions', '[]'::jsonb) AS meta
FROM _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK' AND NOT EXISTS (SELECT 1 FROM _agg)
ORDER BY 1;
