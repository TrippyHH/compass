-- 指标：sales.order_count（下单订单数，单位：单）
-- 粒度：一行订单（按 order_header.ordered_at 左闭右开统计，含取消单，按商品筛选使用 EXISTS 防扇出重复计数）
-- 完整度依据：OMS 来源在 as_of 前的最新水位 complete_through 需覆盖业务窗口右端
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
    (
      ((p->>'start')::date::timestamp) AT TIME ZONE COALESCE(NULLIF(p->>'timezone', ''), 'Asia/Shanghai')
    ) AS ts_start,
    (
      ((p->>'end')::date::timestamp) AT TIME ZONE COALESCE(NULLIF(p->>'timezone', ''), 'Asia/Shanghai')
    ) AS ts_end
  FROM _in
),
_rel AS (
  -- 数据版本由 Agent 受管连接按表级权限预检后注入 $2::jsonb，避免受限角色直接读取 dataset_release 触发权限拒绝
  SELECT COALESCE(NULLIF(a->>'data_release', ''), 'unknown') AS release_id
  FROM _in
),
_wm AS (
  SELECT w.complete_through, w.status
  FROM retail_course.source_watermark w
  CROSS JOIN _cfg c
  WHERE w.tenant_id = c.tid
    AND w.source_system = 'OMS'
    AND w.observed_at <= c.k_at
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
_base AS (
  SELECT
    o.order_id,
    (o.ordered_at AT TIME ZONE c.tz)::date AS biz_day,
    o.channel_id,
    COALESCE(ch.channel_name, '渠道#' || o.channel_id::text) AS channel_name,
    o.region_id,
    COALESCE(g.geo_name, '地区#' || o.region_id::text) AS region_name,
    o.selling_site_id,
    COALESCE(st.site_name, '未归属') AS site_name
  FROM retail_course.order_header o
  CROSS JOIN _cfg c
  LEFT JOIN retail_course.channel ch
    ON ch.tenant_id = o.tenant_id AND ch.channel_id = o.channel_id
  LEFT JOIN retail_course.geo_area g
    ON g.tenant_id = o.tenant_id AND g.geo_id = o.region_id
  LEFT JOIN retail_course.site st
    ON st.tenant_id = o.tenant_id AND st.site_id = o.selling_site_id
  WHERE o.tenant_id = c.tid
    AND o.ordered_at >= c.ts_start
    AND o.ordered_at < c.ts_end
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
      NOT (c.f ? 'sku_id' OR c.f ? 'spu_id' OR c.f ? 'category_id')
      OR EXISTS (
        SELECT 1
        FROM retail_course.order_line ol
        JOIN retail_course.sku sk ON sk.tenant_id = ol.tenant_id AND sk.sku_id = ol.sku_id
        JOIN retail_course.spu sp ON sp.tenant_id = sk.tenant_id AND sp.spu_id = sk.spu_id
        WHERE ol.tenant_id = o.tenant_id
          AND ol.order_id = o.order_id
          AND ol.region_id = o.region_id
          AND ol.available_at <= c.k_at
          AND (
            NOT (c.f ? 'sku_id')
            OR ol.sku_id = ANY (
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
    COUNT(DISTINCT b.order_id)::numeric AS val
  FROM _base b
  CROSS JOIN _cfg c
  GROUP BY 1, 2
)
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  NULL::numeric AS value,
  g.gate_status AS status,
  'order'::text AS unit,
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
  'order'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object('source_system', 'OMS', 'complete_through', g.complete_through) AS meta
FROM _agg a CROSS JOIN _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK'
UNION ALL
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  CASE WHEN c.grp = 'total' THEN 0::numeric ELSE NULL::numeric END AS value,
  CASE WHEN c.grp = 'total' THEN 'OK'::text ELSE 'NO_FACTS'::text END AS status,
  'order'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object('source_system', 'OMS', 'complete_through', g.complete_through) AS meta
FROM _gate g CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE g.gate_status = 'OK' AND NOT EXISTS (SELECT 1 FROM _agg)
ORDER BY 1;
