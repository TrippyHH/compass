-- Owner web/main. Feature 958. No changes to existing Run snapshots.
-- Up Migration
SET LOCAL lock_timeout = '2s';

ALTER TABLE web.evalops_case
  ALTER COLUMN task_id DROP NOT NULL,
  ADD COLUMN namespace text,
  ADD COLUMN external_id text,
  ADD COLUMN source_revision integer,
  ADD COLUMN source_digest text,
  DROP CONSTRAINT evalops_case_source_kind_check,
  DROP CONSTRAINT evalops_case_check,
  DROP CONSTRAINT evalops_case_check1,
  ADD CONSTRAINT evalops_case_source CHECK ((
    payload @> jsonb_build_object(
      'tenant_id',tenant_id,'workspace_id',workspace_id,'case_id',case_id,'case_version',case_version,
      'dictionary_version',2,'state','candidate','gold',null
    ) AND (
      (source_kind IN ('run','classroom') AND task_id IS NOT NULL
        AND namespace IS NULL AND external_id IS NULL AND source_revision IS NULL AND source_digest IS NULL
        AND payload @> jsonb_build_object(
          'schema_version',2,'source_ref',jsonb_build_object('kind',source_kind,'task_id',task_id)
        )
        AND payload #>> '{source_ref,run_ids,0}' IS NOT DISTINCT FROM task_id)
      OR
      (source_kind IN ('synthetic','manual','import') AND task_id IS NULL
        AND btrim(namespace) <> '' AND btrim(external_id) <> '' AND source_revision > 0
        AND source_digest ~ '^[0-9a-f]{64}$'
        AND payload @> '{"schema_version":3}'::jsonb
        AND payload->'source_ref' = jsonb_build_object(
          'kind',source_kind,'namespace',namespace,'external_id',external_id,
          'source_revision',source_revision,'digest',source_digest
        )
        AND jsonb_typeof(payload #> '{visible_input,question}')='string'
        AND btrim(payload #>> '{visible_input,question}') <> ''
        AND jsonb_typeof(payload #> '{visible_input,history}')='array'
        AND jsonb_typeof(payload->'features')='object' AND jsonb_typeof(payload->'missing')='object'
        AND jsonb_typeof(payload->'origin')='string' AND jsonb_typeof(payload->'provenance')='object'
        AND jsonb_typeof(payload #> '{provenance,material_refs}')='array'
        AND NOT (payload ?| ARRAY['task_id','run_id','run_ids','observed','before','actions',
            'first_business_action','selected_metric','queries','outcome','observability','proposal','expected']))
    )
  ) IS TRUE),
  ADD CONSTRAINT evalops_case_scope UNIQUE (tenant_id,workspace_id,case_id,case_version);

CREATE UNIQUE INDEX evalops_case_offline_key
  ON web.evalops_case(tenant_id,workspace_id,namespace,external_id,source_revision)
  WHERE source_kind IN ('synthetic','manual','import');

CREATE TABLE web.evalops_import_batch (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  batch_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  namespace text NOT NULL,
  package_id text NOT NULL,
  package_revision integer NOT NULL CHECK (package_revision>0),
  content_digest text NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
  plan_digest text NOT NULL CHECK (plan_digest ~ '^[0-9a-f]{64}$'),
  actor_id uuid NOT NULL,
  receipt jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id,workspace_id) REFERENCES web.workspace(tenant_id,id),
  UNIQUE (tenant_id,workspace_id,namespace,package_id,package_revision),
  UNIQUE (tenant_id,workspace_id,batch_id)
);

CREATE TABLE web.evalops_set (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  import_namespace text,
  set_key text,
  name text NOT NULL CHECK (name=btrim(name) AND char_length(name) BETWEEN 1 AND 48),
  description text NOT NULL CHECK (btrim(description)<>'' AND char_length(description)<=120),
  purposes text[] NOT NULL CHECK (cardinality(purposes)>0),
  sampling_goal text NOT NULL CHECK (sampling_goal IN ('business','capability','risk')),
  tags text[] NOT NULL DEFAULT '{}' CHECK (cardinality(tags)<=3),
  version integer NOT NULL DEFAULT 1 CHECK (version>0),
  revision integer NOT NULL DEFAULT 1 CHECK (revision>0),
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','frozen')),
  plan jsonb,
  invocation jsonb NOT NULL,
  review_policy jsonb NOT NULL DEFAULT '{}',
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_by uuid NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((import_namespace IS NULL)=(set_key IS NULL)),
  FOREIGN KEY (tenant_id,workspace_id) REFERENCES web.workspace(tenant_id,id),
  UNIQUE (tenant_id,workspace_id,name),
  UNIQUE (tenant_id,workspace_id,import_namespace,set_key),
  UNIQUE (tenant_id,workspace_id,set_id)
);

CREATE TABLE web.evalops_set_member (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  membership_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  case_id uuid NOT NULL,
  case_version integer NOT NULL,
  added_by uuid NOT NULL,
  added_at timestamptz NOT NULL DEFAULT now(),
  added_in_version integer NOT NULL CHECK (added_in_version>0),
  removed_by uuid,
  removed_at timestamptz,
  removed_in_version integer CHECK (removed_in_version>=added_in_version),
  topic_ref text,
  origin text,
  failure_ref text,
  family_id text,
  family_status text NOT NULL DEFAULT 'pending' CHECK (family_status IN ('pending','verified')),
  partition text NOT NULL DEFAULT 'unassigned' CHECK (partition IN ('unassigned','validation','test')),
  exposure text NOT NULL DEFAULT 'unknown' CHECK (exposure IN ('unknown','clear','exposed')),
  exposure_ref text,
  stratum text,
  answer_type text CHECK (answer_type IN ('plain','evidence')),
  pair_id text,
  dictionary_version integer NOT NULL DEFAULT 2 CHECK (dictionary_version=2),
  annotation_revision integer NOT NULL DEFAULT 1 CHECK (annotation_revision>0),
  annotation_status text NOT NULL DEFAULT 'pending' CHECK (annotation_status IN ('pending','annotated')),
  labels jsonb NOT NULL DEFAULT '{}',
  note text,
  annotated_by uuid,
  annotated_at timestamptz,
  input_revision integer NOT NULL DEFAULT 1 CHECK (input_revision>0),
  visible_input jsonb NOT NULL,
  script_revision integer NOT NULL DEFAULT 1 CHECK (script_revision>0),
  script jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(script)='array'),
  environment_revision integer NOT NULL DEFAULT 1 CHECK (environment_revision>0),
  environment jsonb NOT NULL DEFAULT '{}',
  material_digest text NOT NULL CHECK (material_digest ~ '^[0-9a-f]{64}$'),
  updated_by uuid NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (num_nonnulls(removed_by,removed_at,removed_in_version) IN (0,3)),
  CHECK (annotation_status<>'annotated' OR (annotated_by IS NOT NULL AND annotated_at IS NOT NULL)),
  CHECK (partition<>'test' OR exposure='clear'),
  FOREIGN KEY (tenant_id,workspace_id,set_id) REFERENCES web.evalops_set(tenant_id,workspace_id,set_id),
  FOREIGN KEY (tenant_id,workspace_id,case_id,case_version)
    REFERENCES web.evalops_case(tenant_id,workspace_id,case_id,case_version),
  UNIQUE (tenant_id,workspace_id,set_id,membership_id),
  UNIQUE (tenant_id,workspace_id,set_id,membership_id,case_id,case_version)
);
CREATE UNIQUE INDEX evalops_member_active ON web.evalops_set_member(set_id,case_id) WHERE removed_at IS NULL;
CREATE INDEX evalops_active_family ON web.evalops_set_member(tenant_id,workspace_id,family_id,set_id) WHERE removed_at IS NULL;

CREATE TABLE web.evalops_set_change (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  change_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  version integer NOT NULL CHECK (version>0),
  revision integer NOT NULL CHECK (revision>0),
  action text NOT NULL,
  actor_id uuid NOT NULL,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  request_id uuid NOT NULL,
  request_digest text NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
  affected_ids text[] NOT NULL DEFAULT '{}',
  diff jsonb NOT NULL DEFAULT '{}',
  receipt jsonb NOT NULL,
  FOREIGN KEY (tenant_id,workspace_id,set_id) REFERENCES web.evalops_set(tenant_id,workspace_id,set_id),
  UNIQUE (tenant_id,workspace_id,actor_id,request_id),
  UNIQUE (set_id,version,revision,action)
);

CREATE TABLE web.evalops_gold_proposal (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  proposal_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  membership_id uuid NOT NULL,
  batch_id uuid NOT NULL,
  material_digest text NOT NULL CHECK (material_digest ~ '^[0-9a-f]{64}$'),
  proposer_ref text,
  payload jsonb NOT NULL,
  evidence_refs jsonb NOT NULL,
  checks jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id,workspace_id,set_id,membership_id)
    REFERENCES web.evalops_set_member(tenant_id,workspace_id,set_id,membership_id),
  FOREIGN KEY (tenant_id,workspace_id,batch_id) REFERENCES web.evalops_import_batch(tenant_id,workspace_id,batch_id),
  UNIQUE (tenant_id,workspace_id,batch_id,membership_id)
);
CREATE INDEX evalops_proposal_member ON web.evalops_gold_proposal(membership_id,created_at DESC);

CREATE TABLE web.evalops_gold_standard (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  gold_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  membership_id uuid NOT NULL UNIQUE,
  created_in_version integer NOT NULL CHECK (created_in_version>0),
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_by uuid NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  review_round integer NOT NULL DEFAULT 1 CHECK (review_round>0),
  review_status text NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending','submitted','returned','confirmed')),
  current_revision integer,
  confirmed_review_id uuid,
  CHECK ((review_status='confirmed')=(confirmed_review_id IS NOT NULL)),
  CHECK (review_status<>'confirmed' OR current_revision IS NOT NULL),
  FOREIGN KEY (tenant_id,workspace_id,set_id,membership_id)
    REFERENCES web.evalops_set_member(tenant_id,workspace_id,set_id,membership_id),
  UNIQUE (tenant_id,workspace_id,set_id,gold_id),
  UNIQUE (tenant_id,workspace_id,set_id,membership_id,gold_id)
);

CREATE TABLE web.evalops_gold_revision (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  gold_id uuid NOT NULL,
  expectation_revision integer NOT NULL CHECK (expectation_revision>0),
  created_in_version integer NOT NULL CHECK (created_in_version>0),
  review_round integer NOT NULL CHECK (review_round>0),
  method text NOT NULL,
  method_version integer NOT NULL CHECK (method_version>0),
  expected_schema_version integer NOT NULL CHECK (expected_schema_version>0),
  expected jsonb NOT NULL,
  material_snapshot jsonb NOT NULL,
  material_digest text NOT NULL CHECK (material_digest ~ '^[0-9a-f]{64}$'),
  evidence_refs jsonb NOT NULL,
  provenance jsonb NOT NULL,
  basis_digest text NOT NULL CHECK (basis_digest ~ '^[0-9a-f]{64}$'),
  change_reason text NOT NULL,
  created_by uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (gold_id,expectation_revision),
  FOREIGN KEY (tenant_id,workspace_id,set_id,gold_id)
    REFERENCES web.evalops_gold_standard(tenant_id,workspace_id,set_id,gold_id),
  UNIQUE (gold_id,expectation_revision,basis_digest,material_digest)
);

CREATE TABLE web.evalops_gold_review (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  review_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  version integer NOT NULL CHECK (version>0),
  gold_id uuid NOT NULL,
  review_round integer NOT NULL CHECK (review_round>0),
  actor_id uuid NOT NULL,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  action text NOT NULL CHECK (action IN ('save','submit','return','confirm')),
  material_digest text NOT NULL CHECK (material_digest ~ '^[0-9a-f]{64}$'),
  submission_id uuid REFERENCES web.evalops_gold_review(review_id),
  independent_answer jsonb,
  expectation_revision integer,
  basis_digest text,
  confidence text CHECK (confidence IN ('Silver','Gold')),
  specialty text,
  roster_revision text,
  justification text,
  differences jsonb,
  missing_fields text[] NOT NULL DEFAULT '{}',
  CHECK (action NOT IN ('save','submit') OR
    (independent_answer IS NOT NULL AND expectation_revision IS NULL AND confidence IS NULL AND submission_id IS NULL)),
  CHECK (action<>'confirm' OR
    (submission_id IS NOT NULL AND expectation_revision IS NOT NULL AND basis_digest IS NOT NULL AND justification IS NOT NULL)),
  CHECK (action<>'return' OR (justification IS NOT NULL AND cardinality(missing_fields)>0)),
  CHECK (confidence IS NULL OR action='confirm'),
  CHECK (confidence<>'Gold' OR (specialty IS NOT NULL AND roster_revision IS NOT NULL)),
  FOREIGN KEY (tenant_id,workspace_id,set_id,gold_id)
    REFERENCES web.evalops_gold_standard(tenant_id,workspace_id,set_id,gold_id),
  FOREIGN KEY (gold_id,expectation_revision,basis_digest,material_digest)
    REFERENCES web.evalops_gold_revision(gold_id,expectation_revision,basis_digest,material_digest),
  UNIQUE (gold_id,expectation_revision,review_id),
  UNIQUE (gold_id,expectation_revision,review_id,basis_digest)
);
CREATE UNIQUE INDEX evalops_review_submission ON web.evalops_gold_review
  (gold_id,version,review_round,actor_id,material_digest) WHERE action='submit';
CREATE INDEX evalops_review_timeline ON web.evalops_gold_review(gold_id,review_round,occurred_at);

ALTER TABLE web.evalops_gold_standard
  ADD FOREIGN KEY (gold_id,current_revision) REFERENCES web.evalops_gold_revision(gold_id,expectation_revision),
  ADD FOREIGN KEY (gold_id,current_revision,confirmed_review_id)
    REFERENCES web.evalops_gold_review(gold_id,expectation_revision,review_id);

CREATE TABLE web.evalops_set_release (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  version integer NOT NULL CHECK (version>0),
  revision integer NOT NULL CHECK (revision>0),
  bundle_schema_version integer NOT NULL DEFAULT 1 CHECK (bundle_schema_version>0),
  manifest jsonb NOT NULL,
  companion jsonb NOT NULL,
  content_digest text NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
  published_by uuid NOT NULL,
  published_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (set_id,version),
  FOREIGN KEY (tenant_id,workspace_id,set_id) REFERENCES web.evalops_set(tenant_id,workspace_id,set_id),
  UNIQUE (tenant_id,workspace_id,set_id,version)
);

CREATE TABLE web.evalops_set_release_member (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL,
  version integer NOT NULL,
  case_id uuid NOT NULL,
  case_version integer NOT NULL,
  membership_id uuid NOT NULL,
  partition text NOT NULL CHECK (partition IN ('validation','test')),
  gold_id uuid NOT NULL,
  expectation_revision integer NOT NULL,
  review_id uuid NOT NULL,
  basis_digest text NOT NULL,
  PRIMARY KEY (set_id,version,case_id),
  FOREIGN KEY (tenant_id,workspace_id,set_id,version)
    REFERENCES web.evalops_set_release(tenant_id,workspace_id,set_id,version),
  FOREIGN KEY (tenant_id,workspace_id,set_id,membership_id,case_id,case_version)
    REFERENCES web.evalops_set_member(tenant_id,workspace_id,set_id,membership_id,case_id,case_version),
  FOREIGN KEY (tenant_id,workspace_id,set_id,membership_id,gold_id)
    REFERENCES web.evalops_gold_standard(tenant_id,workspace_id,set_id,membership_id,gold_id),
  FOREIGN KEY (gold_id,expectation_revision,review_id,basis_digest)
    REFERENCES web.evalops_gold_review(gold_id,expectation_revision,review_id,basis_digest)
);
CREATE INDEX evalops_release_revision ON web.evalops_set_release_member(gold_id,expectation_revision);

GRANT SELECT,INSERT,UPDATE ON web.evalops_set, web.evalops_set_member, web.evalops_gold_standard TO compass_web_runtime;
GRANT SELECT,INSERT ON web.evalops_import_batch, web.evalops_set_change, web.evalops_gold_proposal,
  web.evalops_gold_revision, web.evalops_gold_review, web.evalops_set_release, web.evalops_set_release_member TO compass_web_runtime;

-- Down Migration
DO $$ BEGIN RAISE EXCEPTION 'Restore the verified web/main backup to recover the previous version'; END $$;
