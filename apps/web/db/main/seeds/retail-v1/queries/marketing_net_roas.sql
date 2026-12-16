-- 指标：marketing.net_roas（平台归因净回报倍数，单位：倍）
-- 粒度：活动 × 平台渠道 × 归因日；严格要求全租户权限（禁止按地区筛选/下钻或区域受限身份执行）
-- 归因固定 PLATFORM_LAST_CLICK_7D / model_version='1' 取 as_of 内最高 report_version；消耗须查齐 7 个计划地区（1..7）后求和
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
    COALESCE((a->>'full_tenant')::boolean, false) AS full_tenant
  FROM _in
),
_rel AS (
  -- 数据版本由 Agent 受管连接按表级权限预检后注入 $2::jsonb，避免受限角色直接读取 dataset_release 触发权限拒绝
  SELECT COALESCE(NULLIF(a->>'data_release', ''), 'unknown') AS release_id
  FROM _in
),
_scope_gate AS (
  SELECT
    CASE
      WHEN NOT c.full_tenant OR c.grp = 'region' OR (c.f ? 'region_id')
      THEN 'REGION_SCOPE_REQUIRED_FULL_TENANT'
      ELSE 'OK'
    END AS scope_status
  FROM _cfg c
),
-- 枚举在业务窗口内处于生效区间的平台渠道活动日（先过滤活动与渠道条件）
_days AS (
  SELECT
    cp.campaign_id,
    cp.campaign_name,
    cp.target_channel_id AS channel_id,
    COALESCE(ch.channel_name, '渠道#' || cp.target_channel_id::text) AS channel_name,
    gs::date AS cohort_date
  FROM retail_course.campaign cp
  JOIN retail_course.channel ch
    ON ch.tenant_id = cp.tenant_id AND ch.channel_id = cp.target_channel_id
  CROSS JOIN _cfg c
  CROSS JOIN _scope_gate sg
  CROSS JOIN LATERAL generate_series(
    GREATEST(c.d_start, (cp.starts_at AT TIME ZONE c.tz)::date),
    LEAST((c.d_end - INTERVAL '1 day')::date, ((cp.ends_at - INTERVAL '1 microsecond') AT TIME ZONE c.tz)::date),
    INTERVAL '1 day'
  ) AS gs
  WHERE sg.scope_status = 'OK'
    AND cp.tenant_id = c.tid
    AND cp.available_at <= c.k_at
    AND ch.channel_type = 'PLATFORM'
    AND (
      NOT (c.f ? 'campaign_id')
      OR cp.campaign_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'campaign_id') = 'array' THEN c.f->'campaign_id' ELSE jsonb_build_array(c.f->'campaign_id') END
        ) elem
      )
    )
    AND (
      NOT (c.f ? 'channel_id')
      OR cp.target_channel_id = ANY (
        SELECT (elem)::bigint FROM jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(c.f->'channel_id') = 'array' THEN c.f->'channel_id' ELSE jsonb_build_array(c.f->'channel_id') END
        ) elem
      )
    )
),
-- 仅保留存在平台归因 feed 覆盖或已被显式筛选的活动集合
_eligible_days AS (
  SELECT d.*
  FROM _days d
  CROSS JOIN _cfg c
  WHERE (c.f ? 'campaign_id')
     OR EXISTS (
       SELECT 1
       FROM retail_course.campaign_attribution_daily ca
       WHERE ca.tenant_id = c.tid
         AND ca.campaign_id = d.campaign_id
         AND ca.channel_id = d.channel_id
         AND ca.attribution_model = 'PLATFORM_LAST_CLICK_7D'
         AND ca.model_version = '1'
         AND ca.available_at <= c.k_at
     )
),
-- 每个活动日取 as_of 前可见的最高归因 report_version
_latest_attr AS (
  SELECT DISTINCT ON (ca.campaign_id, ca.channel_id, ca.cohort_date)
    ca.campaign_id,
    ca.channel_id,
    ca.cohort_date,
    ca.report_version,
    ca.coverage_status,
    ca.attributed_paid_cent,
    ca.attributed_refund_cent
  FROM retail_course.campaign_attribution_daily ca
  CROSS JOIN _cfg c
  WHERE ca.tenant_id = c.tid
    AND ca.attribution_model = 'PLATFORM_LAST_CLICK_7D'
    AND ca.model_version = '1'
    AND ca.cohort_date >= c.d_start
    AND ca.cohort_date < c.d_end
    AND ca.available_at <= c.k_at
  ORDER BY ca.campaign_id, ca.channel_id, ca.cohort_date, ca.report_version DESC, ca.available_at DESC
),
-- 每个活动日×地区取 as_of 前可见的最高消耗 report_version，再按活动日汇总并校验 7 个地区齐备
_latest_spend_region AS (
  SELECT DISTINCT ON (cd.campaign_id, cd.channel_id, cd.report_date, cd.region_id)
    cd.campaign_id,
    cd.channel_id,
    cd.report_date,
    cd.region_id,
    cd.report_version,
    cd.spend_cent
  FROM retail_course.campaign_daily cd
  CROSS JOIN _cfg c
  WHERE cd.tenant_id = c.tid
    AND cd.report_date >= c.d_start
    AND cd.report_date < c.d_end
    AND cd.available_at <= c.k_at
  ORDER BY cd.campaign_id, cd.channel_id, cd.report_date, cd.region_id, cd.report_version DESC, cd.available_at DESC
),
_spend_day AS (
  SELECT
    campaign_id,
    channel_id,
    report_date,
    COUNT(DISTINCT region_id) FILTER (WHERE region_id BETWEEN 1 AND 7)::integer AS region_count,
    SUM(spend_cent)::numeric AS spend_cent,
    MAX(report_version)::integer AS max_spend_version
  FROM _latest_spend_region
  GROUP BY campaign_id, channel_id, report_date
),
_day_eval AS (
  SELECT
    d.campaign_id,
    d.campaign_name,
    d.channel_id,
    d.channel_name,
    d.cohort_date,
    a.report_version AS attr_version,
    a.coverage_status,
    CASE WHEN a.coverage_status = 'KNOWN' THEN (a.attributed_paid_cent - a.attributed_refund_cent)::numeric ELSE NULL END AS net_attr_cent,
    s.spend_cent,
    COALESCE(s.region_count, 0) AS spend_region_count,
    s.max_spend_version,
    CASE
      WHEN a.report_version IS NULL THEN 'MISSING_ATTRIBUTION'
      WHEN a.coverage_status <> 'KNOWN' THEN 'COVERAGE_UNKNOWN'
      WHEN COALESCE(s.region_count, 0) < 7 THEN 'INCOMPLETE_SPEND'
      ELSE 'OK'
    END AS day_status
  FROM _eligible_days d
  LEFT JOIN _latest_attr a
    ON a.campaign_id = d.campaign_id AND a.channel_id = d.channel_id AND a.cohort_date = d.cohort_date
  LEFT JOIN _spend_day s
    ON s.campaign_id = d.campaign_id AND s.channel_id = d.channel_id AND s.report_date = d.cohort_date
),
_grouped AS (
  SELECT
    CASE c.grp
      WHEN 'day' THEN to_char(e.cohort_date, 'YYYY-MM-DD')
      WHEN 'campaign' THEN e.campaign_id::text
      WHEN 'channel' THEN e.channel_id::text
      ELSE 'total'
    END AS group_key,
    CASE c.grp
      WHEN 'day' THEN to_char(e.cohort_date, 'YYYY-MM-DD')
      WHEN 'campaign' THEN e.campaign_name
      WHEN 'channel' THEN e.channel_name
      ELSE '总计'
    END AS group_label,
    COUNT(*)::integer AS expected_days,
    COUNT(*) FILTER (WHERE e.day_status = 'MISSING_ATTRIBUTION')::integer AS missing_attr_days,
    COUNT(*) FILTER (WHERE e.day_status = 'COVERAGE_UNKNOWN')::integer AS unknown_cov_days,
    COUNT(*) FILTER (WHERE e.day_status = 'INCOMPLETE_SPEND')::integer AS incomplete_spend_days,
    SUM(e.net_attr_cent) AS total_net_attr_cent,
    SUM(e.spend_cent) AS total_spend_cent,
    ARRAY_AGG(DISTINCT e.attr_version) FILTER (WHERE e.attr_version IS NOT NULL) AS attr_versions,
    ARRAY_AGG(DISTINCT e.max_spend_version) FILTER (WHERE e.max_spend_version IS NOT NULL) AS spend_versions
  FROM _day_eval e
  CROSS JOIN _cfg c
  GROUP BY 1, 2
)
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  NULL::numeric AS value,
  sg.scope_status AS status,
  'ratio'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object('reason', '平台归因指标无地区粒度，仅允许全租户授权执行且不可按地区筛选或下钻') AS meta
FROM _scope_gate sg CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE sg.scope_status <> 'OK'
UNION ALL
SELECT
  g.group_key,
  g.group_label,
  CASE
    WHEN g.missing_attr_days = 0 AND g.unknown_cov_days = 0 AND g.incomplete_spend_days = 0 AND COALESCE(g.total_spend_cent, 0) > 0
    THEN g.total_net_attr_cent / g.total_spend_cent
    ELSE NULL::numeric
  END AS value,
  CASE
    WHEN g.missing_attr_days > 0 THEN 'MISSING_ATTRIBUTION'
    WHEN g.unknown_cov_days > 0 THEN 'COVERAGE_UNKNOWN'
    WHEN g.incomplete_spend_days > 0 THEN 'INCOMPLETE_SPEND'
    WHEN COALESCE(g.total_spend_cent, 0) = 0 THEN 'ZERO_SPEND'
    ELSE 'OK'
  END AS status,
  'ratio'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object(
    'expected_days', g.expected_days,
    'numerator_cent', CASE WHEN g.total_net_attr_cent IS NOT NULL THEN g.total_net_attr_cent::text ELSE NULL END,
    'denominator_cent', CASE WHEN g.total_spend_cent IS NOT NULL THEN g.total_spend_cent::text ELSE NULL END,
    'attr_versions', COALESCE(to_jsonb(g.attr_versions), '[]'::jsonb),
    'spend_versions', COALESCE(to_jsonb(g.spend_versions), '[]'::jsonb),
    'missing_attr_days', g.missing_attr_days,
    'unknown_cov_days', g.unknown_cov_days,
    'incomplete_spend_days', g.incomplete_spend_days
  ) AS meta
FROM _grouped g CROSS JOIN _scope_gate sg CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE sg.scope_status = 'OK'
UNION ALL
SELECT
  'total'::text AS group_key,
  '总计'::text AS group_label,
  NULL::numeric AS value,
  'NO_APPLICABLE_CAMPAIGNS'::text AS status,
  'ratio'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  r.release_id AS data_release,
  jsonb_build_object('expected_days', 0) AS meta
FROM _scope_gate sg CROSS JOIN _cfg c CROSS JOIN _rel r
WHERE sg.scope_status = 'OK' AND NOT EXISTS (SELECT 1 FROM _grouped)
ORDER BY 1;
