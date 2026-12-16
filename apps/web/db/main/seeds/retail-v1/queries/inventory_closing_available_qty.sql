-- 指标：inventory.closing_available_qty（期末可用库存件数，单位：件）
-- 粒度：期末自然日 D = end - 1，严格校验上海 23:59:59 收盘快照、配货生效组合齐备与 available_qty = sellable_qty - reserved_qty
-- 禁止跨日累加，缺快照组合时不回填前日且总值留空
WITH _in AS (
  SELECT $1::jsonb AS p, $2::jsonb AS a
),
_cfg AS (
  SELECT
    (p->>'start')::date AS d_start,
    (p->>'end')::date AS d_end,
    ((p->>'end')::date - INTERVAL '1 day')::date AS closing_date,
    COALESCE(NULLIF(p->>'timezone', ''), 'Asia/Shanghai') AS tz,
    (p->>'as_of')::timestamptz AS k_at,
    COALESCE(NULLIF(p->>'group_by', ''), 'total') AS grp,
    COALESCE(p->'filters', '{}'::jsonb) AS f,
    (a->>'retail_tenant_id')::smallint AS tid,
    (
      (((p->>'end')::date - INTERVAL '1 day')::date::timestamp + TIME '23:59:59')
      AT TIME ZONE COALESCE(NULLIF(p->>'timezone', ''), 'Asia/Shanghai')
    ) AS closing_ts
  FROM _in
),
_rel AS (
  -- 数据版本由 Agent 受管连接按表级权限预检后注入 $2::jsonb，避免受限角色直接读取 dataset_release 触发权限拒绝
  SELECT COALESCE(NULLIF(a->>'data_release', ''), 'unknown') AS release_id
  FROM _in
),
_bounds AS (
  SELECT MIN(snapshot_date) AS first_snapshot_date
  FROM retail_course.inventory_snapshot s
  CROSS JOIN _cfg c
  WHERE s.tenant_id = c.tid
),
_time_gate AS (
  SELECT
    CASE
      WHEN b.first_snapshot_date IS NULL OR c.closing_date < b.first_snapshot_date THEN 'OUT_OF_COVERAGE'
      WHEN c.k_at < c.closing_ts THEN 'PERIOD_NOT_CLOSED'
      ELSE 'OK'
    END AS gate_status,
    b.first_snapshot_date
  FROM _bounds b CROSS JOIN _cfg c
),
-- 根据配货有效期与过滤条件计算期末日 D 应有的（持货地点 × SKU）去重集合
_expected AS (
  SELECT DISTINCT
    asmt.site_id,
    asmt.region_id,
    asmt.sku_id,
    COALESCE(st.site_name, '地点#' || asmt.site_id::text) AS site_name,
    COALESCE(g.geo_name, '地区#' || asmt.region_id::text) AS region_name,
    COALESCE(sk.sku_code, 'SKU#' || asmt.sku_id::text) AS sku_label,
    sk.spu_id,
    COALESCE(sp.spu_name, 'SPU#' || sk.spu_id::text) AS spu_label,
    sp.category_id,
    COALESCE(cat.category_name, '品类#' || sp.category_id::text) AS category_label
  FROM retail_course.assortment asmt
  JOIN retail_course.sku sk
    ON sk.tenant_id = asmt.tenant_id AND sk.sku_id = asmt.sku_id
  JOIN retail_course.spu sp
    ON sp.tenant_id = sk.tenant_id AND sp.spu_id = sk.spu_id
  LEFT JOIN retail_course.category cat
    ON cat.tenant_id = sp.tenant_id AND cat.category_id = sp.category_id
  LEFT JOIN retail_course.site st
    ON st.tenant_id = asmt.tenant_id AND st.site_id = asmt.site_id
  LEFT JOIN retail_course.geo_area g
    ON g.tenant_id = asmt.tenant_id AND g.geo_id = asmt.region_id
  CROSS JOIN _cfg c
  CROSS JOIN _time_gate tg
  WHERE tg.gate_status = 'OK'
    AND asmt.tenant_id = c.tid
    AND asmt.valid_from <= c.closing_date
    AND c.closing_date < asmt.valid_to
    AND asmt.available_at <= c.k_at
    AND (
      NOT (c.f ? 'site_id')
      OR asmt.site_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'site_id') = 'array' THEN c.f->'site_id' ELSE jsonb_build_array(c.f->'site_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'region_id')
      OR asmt.region_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'region_id') = 'array' THEN c.f->'region_id' ELSE jsonb_build_array(c.f->'region_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'sku_id')
      OR asmt.sku_id = ANY (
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
_joined AS (
  SELECT
    e.*,
    sn.available_qty,
    sn.sellable_qty,
    sn.reserved_qty,
    (sn.available_qty IS NOT NULL) AS arrived,
    (sn.available_qty IS NOT NULL AND sn.available_qty = sn.sellable_qty - sn.reserved_qty) AS balanced
  FROM _expected e
  CROSS JOIN _cfg c
  LEFT JOIN retail_course.inventory_snapshot sn
    ON sn.tenant_id = c.tid
   AND sn.snapshot_date = c.closing_date
   AND sn.site_id = e.site_id
   AND sn.region_id = e.region_id
   AND sn.sku_id = e.sku_id
   AND sn.as_of = c.closing_ts
   AND sn.available_at <= c.k_at
),
_grouped AS (
  SELECT
    CASE c.grp
      WHEN 'day' THEN to_char(c.closing_date, 'YYYY-MM-DD')
      WHEN 'site' THEN j.site_id::text
      WHEN 'region' THEN j.region_id::text
      WHEN 'sku' THEN j.sku_id::text
      WHEN 'spu' THEN j.spu_id::text
      WHEN 'category' THEN j.category_id::text
      ELSE 'total'
    END AS group_key,
    CASE c.grp
      WHEN 'day' THEN to_char(c.closing_date, 'YYYY-MM-DD')
      WHEN 'site' THEN j.site_name
      WHEN 'region' THEN j.region_name
      WHEN 'sku' THEN j.sku_label
      WHEN 'spu' THEN j.spu_label
      WHEN 'category' THEN j.category_label
      ELSE '总计'
    END AS group_label,
    COUNT(*)::integer AS expected_pairs,
    COUNT(*) FILTER (WHERE j.arrived)::integer AS arrived_pairs,
    COUNT(*) FILTER (WHERE j.arrived AND NOT j.balanced)::integer AS imbalanced_pairs,
    SUM(j.available_qty)::numeric AS qty_sum,
    COALESCE(
      jsonb_agg(jsonb_build_object('site_id', j.site_id, 'sku_id', j.sku_id)) FILTER (WHERE NOT j.arrived),
      '[]'::jsonb
    ) AS missing_pairs
  FROM _joined j
  CROSS JOIN _cfg c
  GROUP BY 1, 2
)
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  NULL::numeric AS value,
  tg.gate_status AS status,
  'unit'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object(
    'closing_date', to_char(c.closing_date, 'YYYY-MM-DD'),
    'closing_ts', c.closing_ts,
    'first_snapshot_date', tg.first_snapshot_date
  ) AS meta
FROM _time_gate tg CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE tg.gate_status <> 'OK'
UNION ALL
SELECT
  g.group_key,
  g.group_label,
  CASE
    WHEN g.arrived_pairs = g.expected_pairs AND g.imbalanced_pairs = 0 THEN g.qty_sum
    ELSE NULL::numeric
  END AS value,
  CASE
    WHEN g.arrived_pairs = 0 THEN 'SNAPSHOT_NOT_ARRIVED'
    WHEN g.arrived_pairs < g.expected_pairs THEN 'PARTIAL_SNAPSHOT'
    WHEN g.imbalanced_pairs > 0 THEN 'QTY_IMBALANCE'
    ELSE 'OK'
  END AS status,
  'unit'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object(
    'closing_date', to_char(c.closing_date, 'YYYY-MM-DD'),
    'closing_ts', c.closing_ts,
    'expected_pairs', g.expected_pairs,
    'arrived_pairs', g.arrived_pairs,
    'imbalanced_pairs', g.imbalanced_pairs,
    'missing_pairs_sample', (SELECT COALESCE(jsonb_agg(elem), '[]'::jsonb) FROM (SELECT elem FROM jsonb_array_elements(g.missing_pairs) elem LIMIT 20) s)
  ) AS meta
FROM _grouped g CROSS JOIN _time_gate tg CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE tg.gate_status = 'OK'
UNION ALL
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  NULL::numeric AS value,
  'NO_ASSORTMENT'::text AS status,
  'unit'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object('closing_date', to_char(c.closing_date, 'YYYY-MM-DD'), 'expected_pairs', 0) AS meta
FROM _time_gate tg CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE tg.gate_status = 'OK' AND NOT EXISTS (SELECT 1 FROM _grouped)
ORDER BY 1;
