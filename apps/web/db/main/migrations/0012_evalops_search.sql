-- Owner web/main. Feature 959. Preserve the v2 snapshot as the only write source.
-- Up Migration
SET LOCAL lock_timeout = '2s';

-- Add all stored projections in one table rewrite. Unknown values remain SQL NULL.
ALTER TABLE web.evalops_case
  ADD COLUMN domain text GENERATED ALWAYS AS (payload #>> '{features,domain}') STORED,
  ADD COLUMN difficulty text GENERATED ALWAYS AS (payload #>> '{features,difficulty}') STORED,
  ADD COLUMN input_mode text GENERATED ALWAYS AS (payload #>> '{features,input_mode}') STORED,
  ADD COLUMN skill_selection text GENERATED ALWAYS AS (payload #>> '{features,skill_selection}') STORED,
  ADD COLUMN involves_metric boolean GENERATED ALWAYS AS ((payload #>> '{features,involves_metric}')::boolean) STORED,
  ADD COLUMN mentions_metric boolean GENERATED ALWAYS AS ((payload #>> '{features,mentions_metric}')::boolean) STORED,
  ADD COLUMN specifies_definition boolean GENERATED ALWAYS AS ((payload #>> '{features,specifies_definition}')::boolean) STORED,
  ADD COLUMN tool_dependency text GENERATED ALWAYS AS (payload #>> '{features,tool_dependency}') STORED,
  ADD COLUMN context_dependency text GENERATED ALWAYS AS (payload #>> '{features,context_dependency}') STORED,
  ADD COLUMN memory_dependency text GENERATED ALWAYS AS (payload #>> '{features,memory_dependency}') STORED,
  ADD COLUMN skill_dependency text GENERATED ALWAYS AS (payload #>> '{features,skill_dependency}') STORED,
  ADD COLUMN scene_id text GENERATED ALWAYS AS (payload ->> 'scene_id') STORED,
  ADD COLUMN first_business_action text GENERATED ALWAYS AS (payload ->> 'first_business_action') STORED,
  ADD COLUMN outcome_status text GENERATED ALWAYS AS (payload #>> '{outcome,status}') STORED,
  ADD COLUMN board_published boolean GENERATED ALWAYS AS ((payload #>> '{observed,board_published}')::boolean) STORED;

CREATE INDEX evalops_case_mode
  ON web.evalops_case (tenant_id, workspace_id, input_mode, created_at DESC, case_id)
  WHERE source_kind = 'run';
CREATE INDEX evalops_case_skill
  ON web.evalops_case (tenant_id, workspace_id, skill_selection, created_at DESC, case_id)
  WHERE source_kind = 'run';
CREATE INDEX evalops_case_features
  ON web.evalops_case USING gin (payload jsonb_path_ops)
  WHERE source_kind = 'run';

-- Down Migration
DO $$ BEGIN RAISE EXCEPTION 'Restore the verified web/main backup to recover the previous version'; END $$;
