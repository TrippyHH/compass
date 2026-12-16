-- 指标：channel.first_report_paid_amount（首报渠道商品日报实付金额，单位：人民币分）
-- 粒度：固定 report_version = 1，返回首报实付分及实际明细行数；按天分组时保留无可见明细的日期（NO_REPORT_ROWS）以区分真实零实付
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
      WHEN EXISTS (SELECT 1 FROM _day_status WHERE period_status NOT IN ('PARTIAL', 'COMPLETE')) THEN 'REPORT_INCOMPLETE'
      ELSE 'OK'
    END AS gate_status,
    COALESCE(
      (SELECT jsonb_agg(to_char(report_date, 'YYYY-MM-DD') ORDER BY report_date)
       FROM _day_status WHERE period_status IS NULL OR period_status NOT IN ('PARTIAL', 'COMPLETE')),
      '[]'::jsonb
    ) AS incomplete_dates
),
_rows AS (
  SELECT
    d.report_date,
    d.paid_amount_cent
  FROM retail_course.channel_product_daily d
  CROSS JOIN _cfg c
  CROSS JOIN _gate g
  WHERE g.gate_status = 'OK'
    AND d.tenant_id = c.tid
    AND d.report_version = 1
    AND d.report_date >= c.d_start
    AND d.report_date < c.d_end
    AND d.available_at <= c.k_at
    AND (
      NOT (c.f ? 'channel_id')
      OR d.channel_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'channel_id') = 'array' THEN c.f->'channel_id' ELSE jsonb_build_array(c.f->'channel_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'region_id')
      OR d.region_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'region_id') = 'array' THEN c.f->'region_id' ELSE jsonb_build_array(c.f->'region_id') END
        ) elem
      )
    )
),
_daily AS (
  SELECT
    to_char(w.report_date, 'YYYY-MM-DD') AS group_key,
    to_char(w.report_date, 'YYYY-MM-DD') AS group_label,
    COUNT(r.paid_amount_cent)::bigint AS row_count,
    COUNT(r.paid_amount_cent) FILTER (WHERE r.paid_amount_cent = 0)::bigint AS zero_amount_rows,
    SUM(r.paid_amount_cent)::numeric AS val
  FROM _window_days w
  LEFT JOIN _rows r ON r.report_date = w.report_date
  GROUP BY w.report_date
),
_total AS (
  SELECT
    'total'::text AS group_key,
    '总计'::text AS group_label,
    COUNT(*)::bigint AS row_count,
    COUNT(*) FILTER (WHERE paid_amount_cent = 0)::bigint AS zero_amount_rows,
    COALESCE(SUM(paid_amount_cent), 0)::numeric AS val
  FROM _rows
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
  jsonb_build_object('asset_id', 'core.channel_product_daily', 'report_version', 1, 'incomplete_dates', g.incomplete_dates) AS meta
FROM _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status <> 'OK'
UNION ALL
SELECT
  d.group_key,
  d.group_label,
  CASE WHEN d.row_count > 0 THEN d.val ELSE NULL::numeric END AS value,
  CASE WHEN d.row_count > 0 THEN 'OK'::text ELSE 'NO_REPORT_ROWS'::text END AS status,
  'cny_cent'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object(
    'asset_id', 'core.channel_product_daily',
    'report_version', 1,
    'row_count', d.row_count,
    'zero_amount_rows', d.zero_amount_rows
  ) AS meta
FROM _daily d CROSS JOIN _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK' AND c.grp = 'day'
UNION ALL
SELECT
  t.group_key,
  t.group_label,
  CASE WHEN t.row_count > 0 THEN t.val ELSE NULL::numeric END AS value,
  CASE WHEN t.row_count > 0 THEN 'OK'::text ELSE 'NO_REPORT_ROWS'::text END AS status,
  'cny_cent'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object(
    'asset_id', 'core.channel_product_daily',
    'report_version', 1,
    'row_count', t.row_count,
    'zero_amount_rows', t.zero_amount_rows
  ) AS meta
FROM _total t CROSS JOIN _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK' AND c.grp <> 'day'
ORDER BY 1;
