"""运维校验与在线就绪探针共用同一份结构要求。"""

# 同名普通索引不能承担向量查询。核对基表、键、操作符类与部分索引谓词。
VECTOR_READY = """
    EXISTS (
        SELECT 1 FROM pg_index i
        JOIN pg_class idx ON idx.oid=i.indexrelid
        JOIN pg_am a ON a.oid=idx.relam
        JOIN pg_opclass op ON op.oid=i.indclass[0]
        JOIN pg_attribute c ON c.attrelid=i.indrelid AND c.attnum=i.indkey[0]
        WHERE i.indexrelid=to_regclass('public.memory_active_embedding_hnsw')
          AND i.indrelid=to_regclass('public.memory_items')
          AND i.indisvalid AND i.indisready AND i.indnkeyatts=1
          AND c.attname='embedding' AND c.atttypmod=1024
          AND a.amname='hnsw' AND op.opcname='vector_cosine_ops'
          AND pg_get_expr(i.indpred,i.indrelid) =
              '(((status)::text = ''active''::text) AND (embedding IS NOT NULL))'
          AND idx.reloptions @> ARRAY['m=16','ef_construction=64']
    )
"""

# 在线探针和迁移工具同时检查运行账号。表可读还不够，必须阻止篡改审计与回执。
OPS_READY = """
  (SELECT count(*)=4 FROM pg_attribute WHERE attrelid=to_regclass('public.memory_items')
   AND NOT attisdropped AND attname IN
     ('hit_count','last_hit_at','conflict_state','consolidation_run_id'))
  AND to_regclass('public.memory_incidents_open_dedup_uk') IS NOT NULL
  AND to_regclass('public.memory_event_once') IS NOT NULL
  AND has_column_privilege('compass_memory_runtime','public.memory_items','embedding','UPDATE')
  AND NOT has_table_privilege('compass_memory_runtime','public.memory_items','DELETE')
  AND NOT EXISTS (
    SELECT FROM unnest(ARRAY['memory_audit_events','memory_deletion_receipts',
       'memory_eval_runs','memory_consolidation_runs','memory_ops_incidents']) AS t(name)
    WHERE to_regclass('public.'||name) IS NULL
       OR NOT has_table_privilege('compass_memory_runtime',to_regclass('public.'||name),'SELECT')
       OR NOT has_table_privilege('compass_memory_runtime',to_regclass('public.'||name),'INSERT')
       OR has_table_privilege('compass_memory_runtime',to_regclass('public.'||name),
            'DELETE,TRUNCATE')
       OR (name IN ('memory_audit_events','memory_deletion_receipts','memory_eval_runs')
           AND has_any_column_privilege('compass_memory_runtime',
             to_regclass('public.'||name),'UPDATE')))
"""
