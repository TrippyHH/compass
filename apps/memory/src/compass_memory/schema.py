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
