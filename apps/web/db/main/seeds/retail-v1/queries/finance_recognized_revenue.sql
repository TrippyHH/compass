-- 指标：finance.recognized_revenue（确认收入，单位：人民币分）
-- 粒度：会计收入分录（revenue_entry.recognized_at 左闭右开；DELIVERY 正项，RETURN_ACCEPTED 负项），同时核验 OMS 与 ERP 水位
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
_wms AS (
  SELECT DISTINCT ON (w.source_system) w.source_system, w.complete_through
  FROM retail_course.source_watermark w
  CROSS JOIN _cfg c
  WHERE w.tenant_id = c.tid AND w.source_system IN ('OMS', 'ERP') AND w.observed_at <= c.k_at
  ORDER BY w.source_system, w.observed_at DESC
),
_gate AS (
  SELECT
    CASE
      WHEN (SELECT COUNT(*) FROM _wms) < 2 THEN 'COVERAGE_UNKNOWN'
      WHEN (SELECT MIN(complete_through) FROM _wms) < (SELECT ts_end FROM _cfg) THEN 'SOURCE_DELAYED'
      ELSE 'OK'
    END AS gate_status,
    (SELECT MIN(complete_through) FROM _wms) AS complete_through
),
_base AS (
  SELECT
    rv.amount_cent,
    (rv.recognized_at AT TIME ZONE c.tz)::date AS biz_day,
    o.channel_id,
    COALESCE(ch.channel_name, '渠道#' || o.channel_id::text) AS channel_name,
    o.region_id,
    COALESCE(g.geo_name, '地区#' || o.region_id::text) AS region_name,
    o.selling_site_id,
    COALESCE(st.site_name, '未归属') AS site_name,
    ou.sku_id,
    COALESCE(sk.sku_code, 'SKU#' || ou.sku_id::text) AS sku_label,
    sk.spu_id,
    COALESCE(sp.spu_name, 'SPU#' || sk.spu_id::text) AS spu_label,
    sp.category_id,
    COALESCE(cat.category_name, '品类#' || sp.category_id::text) AS category_label
  FROM retail_course.revenue_entry rv
  JOIN retail_course.order_unit ou
    ON ou.tenant_id = rv.tenant_id AND ou.order_unit_id = rv.order_unit_id AND ou.region_id = rv.region_id
  JOIN retail_course.order_header o
    ON o.tenant_id = ou.tenant_id AND o.order_id = ou.order_id AND o.region_id = ou.region_id
  JOIN retail_course.sku sk
    ON sk.tenant_id = ou.tenant_id AND sk.sku_id = ou.sku_id
  JOIN retail_course.spu sp
    ON sp.tenant_id = sk.tenant_id AND sp.spu_id = sk.spu_id
  LEFT JOIN retail_course.category cat
    ON cat.tenant_id = sp.tenant_id AND cat.category_id = sp.category_id
  LEFT JOIN retail_course.channel ch
    ON ch.tenant_id = o.tenant_id AND ch.channel_id = o.channel_id
  LEFT JOIN retail_course.geo_area g
    ON g.tenant_id = o.tenant_id AND g.geo_id = o.region_id
  LEFT JOIN retail_course.site st
    ON st.tenant_id = o.tenant_id AND st.site_id = o.selling_site_id
  CROSS JOIN _cfg c
  WHERE rv.tenant_id = c.tid
    AND rv.recognized_at >= c.ts_start
    AND rv.recognized_at < c.ts_end
    AND rv.available_at <= c.k_at
    AND ou.available_at <= c.k_at
    AND o.available_at <= c.k_at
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
    AND (
      NOT (c.f ? 'sku_id')
      OR ou.sku_id = ANY (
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
      WHEN 'day' THEN to_char(b.biz_day, 'YYYY-MM-DD')
      WHEN 'channel' THEN b.channel_id::text
      WHEN 'region' THEN b.region_id::text
      WHEN 'site' THEN COALESCE(b.selling_site_id::text, 'unassigned')
      WHEN 'sku' THEN b.sku_id::text
      WHEN 'spu' THEN b.spu_id::text
      WHEN 'category' THEN b.category_id::text
      ELSE 'total'
    END AS group_key,
    CASE c.grp
      WHEN 'day' THEN to_char(b.biz_day, 'YYYY-MM-DD')
      WHEN 'channel' THEN b.channel_name
      WHEN 'region' THEN b.region_name
      WHEN 'site' THEN b.site_name
      WHEN 'sku' THEN b.sku_label
      WHEN 'spu' THEN b.spu_label
      WHEN 'category' THEN b.category_label
      ELSE '总计'
    END AS group_label,
    SUM(b.amount_cent)::numeric AS val,
    COUNT(*)::bigint AS entry_count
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
  jsonb_build_object('source_systems', ARRAY['OMS', 'ERP'], 'complete_through', g.complete_through) AS meta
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
  jsonb_build_object('source_systems', ARRAY['OMS', 'ERP'], 'complete_through', g.complete_through, 'entry_count', a.entry_count) AS meta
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
  jsonb_build_object('source_systems', ARRAY['OMS', 'ERP'], 'complete_through', g.complete_through, 'entry_count', 0) AS meta
FROM _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK' AND NOT EXISTS (SELECT 1 FROM _agg)
ORDER BY 1;
