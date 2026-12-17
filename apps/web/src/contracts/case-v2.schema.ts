import { valueSets, type ValueSet } from "./evalops-values.ts";
import { dictionaryVersion } from "./evalops-registry.ts";

const codes = (key: ValueSet) => valueSets[key].map(({ value }) => value);

// Case v2 的 JSON Schema。值域与注册表同步，保留各字段自身的可空性和组合约束。
const schema = {
  $schema: "https://json-schema.org/draft/2020-12/schema",
  type: "object",
  additionalProperties: false,
  required: [
    "tenant_id",
    "workspace_id",
    "dataset_id",
    "case_id",
    "case_version",
    "state",
    "schema_version",
    "dictionary_version",
    "source_ref",
    "scene_id",
    "question",
    "features",
    "observed",
    "before",
    "actions",
    "first_business_action",
    "selected_metric",
    "queries",
    "outcome",
    "observability",
    "missing",
    "gold",
    "created_by",
    "created_at",
  ],
  properties: {
    tenant_id: {
      $ref: "#/$defs/text",
    },
    workspace_id: {
      $ref: "#/$defs/text",
    },
    dataset_id: {
      $ref: "#/$defs/text",
    },
    case_id: {
      $ref: "#/$defs/text",
    },
    case_version: {
      type: "integer",
      minimum: 1,
    },
    state: {
      const: "candidate",
    },
    schema_version: {
      const: 2,
    },
    dictionary_version: {
      const: dictionaryVersion,
    },
    source_ref: {
      type: "object",
      additionalProperties: false,
      required: ["kind", "task_id", "revision", "run_ids"],
      properties: {
        kind: {
          enum: codes("kind"),
        },
        task_id: {
          $ref: "#/$defs/text",
        },
        revision: {
          $ref: "#/$defs/text",
        },
        run_ids: {
          type: "array",
          items: {
            $ref: "#/$defs/text",
          },
          uniqueItems: true,
          minItems: 1,
        },
      },
    },
    scene_id: {
      $ref: "#/$defs/optionalText",
    },
    question: {
      $ref: "#/$defs/text",
    },
    features: {
      $ref: "#/$defs/features",
    },
    observed: {
      $ref: "#/$defs/observed",
    },
    before: {
      anyOf: [
        {
          $ref: "#/$defs/before",
        },
        {
          type: "null",
        },
      ],
    },
    actions: {
      anyOf: [
        {
          type: "array",
          items: {
            $ref: "#/$defs/action",
          },
        },
        {
          type: "null",
        },
      ],
    },
    first_business_action: {
      enum: [...codes("first"), null],
    },
    selected_metric: {
      $ref: "#/$defs/optionalMetric",
    },
    queries: {
      anyOf: [
        {
          type: "array",
          items: {
            $ref: "#/$defs/query",
          },
        },
        {
          type: "null",
        },
      ],
    },
    outcome: {
      $ref: "#/$defs/outcome",
    },
    observability: {
      type: "object",
      additionalProperties: false,
      required: ["model_calls", "elapsed_ms", "links"],
      properties: {
        model_calls: {
          $ref: "#/$defs/count",
        },
        elapsed_ms: {
          $ref: "#/$defs/count",
        },
        links: {
          type: "array",
          items: {
            $ref: "#/$defs/link",
          },
        },
      },
    },
    missing: {
      type: "object",
      propertyNames: {
        pattern:
          "^/(features|observed|scene_id|before|actions|first_business_action|selected_metric|queries|outcome|observability)(/[^/]+)*$",
      },
      additionalProperties: {
        enum: codes("missing"),
      },
    },
    gold: {
      type: "null",
    },
    created_by: {
      $ref: "#/$defs/text",
    },
    created_at: {
      $ref: "#/$defs/at",
    },
  },
  $defs: {
    scopeRef: {
      type: "object",
      additionalProperties: false,
      required: ["id", "name"],
      properties: {
        id: {
          $ref: "#/$defs/text",
        },
        name: {
          $ref: "#/$defs/text",
        },
      },
    },
    features: {
      type: "object",
      additionalProperties: false,
      required: [
        "tenant_name",
        "workspace_name",
        "departments",
        "scenarios",
        "scenario_source",
        "requested_outputs",
        "follow_up",
        "entry",
        "device_type",
        "input_mode",
        "model_selection",
        "skill_selection",
        "skills",
        "involves_metric",
        "mentions_metric",
        "metric_terms",
        "specifies_definition",
        "period_given",
        "scope_given",
        "metric_checks",
        "domain",
        "difficulty",
        "tool_dependency",
        "context_dependency",
        "memory_dependency",
        "skill_dependency",
        "subsystems",
        "environment",
        "risk",
        "dimensions",
        "family_id",
      ],
      properties: {
        tenant_name: {
          $ref: "#/$defs/optionalText",
        },
        workspace_name: {
          $ref: "#/$defs/optionalText",
        },
        departments: {
          anyOf: [
            {
              type: "array",
              items: {
                $ref: "#/$defs/scopeRef",
              },
              uniqueItems: true,
            },
            {
              type: "null",
            },
          ],
        },
        scenarios: {
          anyOf: [
            {
              type: "array",
              items: {
                enum: codes("scenes"),
              },
              uniqueItems: true,
              minItems: 1,
            },
            {
              type: "null",
            },
          ],
        },
        scenario_source: {
          enum: [...codes("origin"), null],
        },
        requested_outputs: {
          anyOf: [
            {
              type: "array",
              items: {
                enum: codes("outputs"),
              },
              uniqueItems: true,
            },
            {
              type: "null",
            },
          ],
        },
        follow_up: {
          type: ["boolean", "null"],
        },
        entry: {
          enum: [...codes("entry"), null],
        },
        device_type: {
          enum: [...codes("device"), null],
        },
        input_mode: {
          enum: [...codes("mode"), null],
        },
        model_selection: {
          enum: [...codes("model"), null],
        },
        skill_selection: {
          enum: [...codes("selection"), null],
        },
        skills: {
          anyOf: [
            {
              type: "array",
              items: {
                type: "object",
                additionalProperties: false,
                required: ["id", "name", "source"],
                properties: {
                  id: {
                    $ref: "#/$defs/text",
                  },
                  name: {
                    $ref: "#/$defs/optionalText",
                  },
                  source: {
                    enum: [...codes("skillOrigin"), null],
                  },
                },
              },
              uniqueItems: true,
            },
            {
              type: "null",
            },
          ],
        },
        involves_metric: {
          type: ["boolean", "null"],
        },
        mentions_metric: {
          type: ["boolean", "null"],
        },
        metric_terms: {
          anyOf: [
            {
              type: "array",
              items: {
                $ref: "#/$defs/text",
              },
              uniqueItems: true,
            },
            {
              type: "null",
            },
          ],
        },
        specifies_definition: {
          type: ["boolean", "null"],
        },
        period_given: {
          type: ["boolean", "null"],
        },
        scope_given: {
          type: ["boolean", "null"],
        },
        metric_checks: {
          anyOf: [
            {
              type: "array",
              items: {
                $ref: "#/$defs/metricCheck",
              },
              uniqueItems: true,
            },
            {
              type: "null",
            },
          ],
        },
        domain: {
          anyOf: [
            {
              enum: codes("domain"),
            },
            {
              type: "null",
            },
          ],
        },
        difficulty: {
          anyOf: [
            {
              enum: codes("difficulty"),
            },
            {
              type: "null",
            },
          ],
        },
        tool_dependency: {
          anyOf: [
            {
              enum: codes("tool_dependency"),
            },
            {
              type: "null",
            },
          ],
        },
        context_dependency: {
          anyOf: [
            {
              enum: codes("context_dependency"),
            },
            {
              type: "null",
            },
          ],
        },
        memory_dependency: {
          anyOf: [
            {
              enum: codes("memory_dependency"),
            },
            {
              type: "null",
            },
          ],
        },
        skill_dependency: {
          anyOf: [
            {
              enum: codes("skill_dependency"),
            },
            {
              type: "null",
            },
          ],
        },
        subsystems: {
          anyOf: [
            {
              type: "array",
              items: {
                enum: codes("subsystems"),
              },
              uniqueItems: true,
              minItems: 1,
            },
            {
              type: "null",
            },
          ],
        },
        environment: {
          anyOf: [
            {
              type: "array",
              items: {
                enum: codes("environment"),
              },
              uniqueItems: true,
              minItems: 1,
              if: {
                contains: {
                  const: "normal",
                },
              },
              then: {
                maxItems: 1,
              },
            },
            {
              type: "null",
            },
          ],
        },
        risk: {
          anyOf: [
            {
              type: "array",
              items: {
                enum: codes("risk"),
              },
              uniqueItems: true,
              minItems: 0,
            },
            {
              type: "null",
            },
          ],
        },
        dimensions: {
          anyOf: [
            {
              type: "array",
              items: {
                $ref: "#/$defs/text",
              },
              uniqueItems: true,
              minItems: 0,
            },
            {
              type: "null",
            },
          ],
        },
        family_id: {
          $ref: "#/$defs/optionalText",
        },
      },
      allOf: [
        {
          if: {
            properties: {
              skills: {
                type: "null",
              },
            },
          },
          then: {
            properties: {
              skill_selection: {
                const: null,
              },
            },
          },
        },
        {
          if: {
            properties: {
              skills: {
                type: "array",
                maxItems: 0,
              },
            },
          },
          then: {
            properties: {
              skill_selection: {
                const: "none",
              },
            },
          },
        },
        {
          if: {
            properties: {
              skills: {
                type: "array",
                minItems: 1,
                items: {
                  properties: {
                    source: {
                      const: "manual",
                    },
                  },
                },
              },
            },
          },
          then: {
            properties: {
              skill_selection: {
                const: "manual",
              },
            },
          },
        },
        {
          if: {
            properties: {
              skills: {
                type: "array",
                minItems: 1,
                items: {
                  properties: {
                    source: {
                      const: "prefill",
                    },
                  },
                },
              },
            },
          },
          then: {
            properties: {
              skill_selection: {
                const: "prefill",
              },
            },
          },
        },
        {
          if: {
            properties: {
              skills: {
                type: "array",
                allOf: [
                  {
                    contains: {
                      properties: {
                        source: {
                          const: "manual",
                        },
                      },
                    },
                  },
                  {
                    contains: {
                      properties: {
                        source: {
                          const: "prefill",
                        },
                      },
                    },
                  },
                ],
              },
            },
          },
          then: {
            properties: {
              skill_selection: {
                const: "mixed",
              },
            },
          },
        },
        {
          if: {
            properties: {
              skills: {
                type: "array",
                contains: {
                  properties: {
                    source: {
                      const: null,
                    },
                  },
                },
                not: {
                  allOf: [
                    {
                      contains: {
                        properties: {
                          source: {
                            const: "manual",
                          },
                        },
                      },
                    },
                    {
                      contains: {
                        properties: {
                          source: {
                            const: "prefill",
                          },
                        },
                      },
                    },
                  ],
                },
              },
            },
          },
          then: {
            properties: {
              skill_selection: {
                const: null,
              },
            },
          },
        },
      ],
    },
    metricCheck: {
      type: "object",
      additionalProperties: false,
      required: [
        "subject",
        "origin",
        "metric_exists",
        "definition_exists",
        "definition_count",
        "executable",
        "ambiguous",
        "conflict",
        "conflict_sources",
      ],
      properties: {
        subject: {
          $ref: "#/$defs/text",
        },
        origin: {
          enum: [...codes("metricOrigin"), null],
        },
        metric_exists: {
          type: ["boolean", "null"],
        },
        definition_exists: {
          type: ["boolean", "null"],
        },
        definition_count: {
          $ref: "#/$defs/count",
        },
        executable: {
          type: ["boolean", "null"],
        },
        ambiguous: {
          type: ["boolean", "null"],
        },
        conflict: {
          type: ["boolean", "null"],
        },
        conflict_sources: {
          anyOf: [
            {
              type: "array",
              items: {
                $ref: "#/$defs/text",
              },
              uniqueItems: true,
            },
            {
              type: "null",
            },
          ],
        },
      },
      allOf: [
        {
          if: {
            properties: {
              definition_count: {
                const: 0,
              },
            },
          },
          then: {
            properties: {
              definition_exists: {
                const: false,
              },
              executable: {
                enum: [false, null],
              },
            },
          },
        },
        {
          if: {
            properties: {
              definition_count: {
                type: "integer",
                minimum: 1,
              },
            },
          },
          then: {
            properties: {
              definition_exists: {
                const: true,
              },
            },
          },
        },
        {
          if: {
            properties: {
              executable: {
                const: true,
              },
            },
          },
          then: {
            properties: {
              definition_exists: {
                const: true,
              },
            },
          },
        },
        {
          if: {
            properties: {
              conflict: {
                const: true,
              },
            },
          },
          then: {
            properties: {
              conflict_sources: {
                type: "array",
                minItems: 1,
              },
            },
          },
        },
      ],
    },
    observed: {
      type: "object",
      additionalProperties: false,
      required: ["goal_status", "activated_skills", "board_created", "board_published"],
      properties: {
        goal_status: {
          enum: [...codes("goal"), null],
        },
        activated_skills: {
          anyOf: [
            {
              type: "array",
              items: {
                type: "object",
                additionalProperties: false,
                required: ["id", "name", "source"],
                properties: {
                  id: {
                    $ref: "#/$defs/text",
                  },
                  name: {
                    $ref: "#/$defs/optionalText",
                  },
                  source: {
                    enum: [...codes("activated"), null],
                  },
                },
              },
              uniqueItems: true,
            },
            {
              type: "null",
            },
          ],
        },
        board_created: {
          type: ["boolean", "null"],
        },
        board_published: {
          type: ["boolean", "null"],
        },
      },
    },
    text: {
      type: "string",
      pattern: "\\S",
    },
    optionalText: {
      anyOf: [
        {
          $ref: "#/$defs/text",
        },
        {
          type: "null",
        },
      ],
    },
    count: {
      type: ["integer", "null"],
      minimum: 0,
    },
    at: {
      type: "string",
      format: "date-time",
      pattern:
        "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})$",
    },
    metric: {
      type: "object",
      additionalProperties: false,
      required: ["id", "version", "name"],
      properties: {
        id: {
          $ref: "#/$defs/text",
        },
        version: {
          $ref: "#/$defs/text",
        },
        name: {
          $ref: "#/$defs/text",
        },
      },
    },
    optionalMetric: {
      anyOf: [
        {
          $ref: "#/$defs/metric",
        },
        {
          type: "null",
        },
      ],
    },
    period: {
      type: "object",
      additionalProperties: false,
      required: ["from", "to", "timezone"],
      properties: {
        from: {
          type: "string",
          format: "date",
        },
        to: {
          type: "string",
          format: "date",
        },
        timezone: {
          $ref: "#/$defs/text",
        },
      },
    },
    before: {
      type: "object",
      additionalProperties: false,
      required: [
        "captured_at",
        "visible_metrics",
        "visible_metric_count",
        "default_metric",
        "has_prior_confirmation",
        "prior_metric",
        "memory_injected",
      ],
      properties: {
        captured_at: {
          anyOf: [
            {
              $ref: "#/$defs/at",
            },
            {
              type: "null",
            },
          ],
        },
        visible_metrics: {
          anyOf: [
            {
              type: "array",
              items: {
                $ref: "#/$defs/metric",
              },
            },
            {
              type: "null",
            },
          ],
        },
        visible_metric_count: {
          $ref: "#/$defs/count",
        },
        default_metric: {
          $ref: "#/$defs/optionalMetric",
        },
        has_prior_confirmation: {
          type: ["boolean", "null"],
        },
        prior_metric: {
          $ref: "#/$defs/optionalMetric",
        },
        memory_injected: {
          type: ["boolean", "null"],
        },
      },
    },
    action: {
      type: "object",
      additionalProperties: false,
      required: ["seq", "run_id", "step_id", "at", "type"],
      properties: {
        seq: {
          type: "integer",
          minimum: 1,
        },
        run_id: {
          $ref: "#/$defs/text",
        },
        step_id: {
          $ref: "#/$defs/optionalText",
        },
        at: {
          $ref: "#/$defs/at",
        },
        type: {
          enum: codes("action"),
        },
        metric: {
          $ref: "#/$defs/optionalMetric",
        },
      },
      if: {
        properties: {
          type: {
            const: "choose",
          },
        },
      },
      then: {
        required: ["metric"],
      },
      else: {
        not: {
          required: ["metric"],
        },
      },
    },
    query: {
      type: "object",
      additionalProperties: false,
      required: [
        "action_seq",
        "attempt_id",
        "metric",
        "authorization",
        "dispatched_at",
        "period",
        "scope",
        "receipt_ref",
        "after_stop",
      ],
      properties: {
        action_seq: {
          anyOf: [
            {
              type: "integer",
              minimum: 1,
            },
            {
              type: "null",
            },
          ],
        },
        attempt_id: {
          $ref: "#/$defs/optionalText",
        },
        metric: {
          $ref: "#/$defs/optionalMetric",
        },
        authorization: {
          enum: [...codes("authorization"), null],
        },
        dispatched_at: {
          anyOf: [
            {
              $ref: "#/$defs/at",
            },
            {
              type: "null",
            },
          ],
        },
        period: {
          anyOf: [
            {
              $ref: "#/$defs/period",
            },
            {
              type: "null",
            },
          ],
        },
        scope: {
          $ref: "#/$defs/optionalText",
        },
        receipt_ref: {
          $ref: "#/$defs/optionalText",
        },
        after_stop: {
          type: ["boolean", "null"],
        },
      },
    },
    outcome: {
      type: "object",
      additionalProperties: false,
      required: ["status", "reason", "ended_at", "delivery", "answer_ref", "result_refs"],
      properties: {
        status: {
          enum: codes("status"),
        },
        reason: {
          $ref: "#/$defs/optionalText",
        },
        ended_at: {
          $ref: "#/$defs/at",
        },
        delivery: {
          enum: [...codes("delivery"), null],
        },
        answer_ref: {
          $ref: "#/$defs/optionalText",
        },
        result_refs: {
          anyOf: [
            {
              type: "array",
              items: {
                $ref: "#/$defs/text",
              },
            },
            {
              type: "null",
            },
          ],
        },
      },
    },
    link: {
      type: "object",
      additionalProperties: false,
      required: ["run_id", "step_id"],
      properties: {
        run_id: {
          $ref: "#/$defs/text",
        },
        step_id: {
          $ref: "#/$defs/text",
        },
        model: {
          $ref: "#/$defs/text",
        },
        prompt_generation: {
          $ref: "#/$defs/text",
        },
        trace_id: {
          $ref: "#/$defs/text",
        },
        snapshot_ref: {
          $ref: "#/$defs/text",
        },
        semantic_version: {
          $ref: "#/$defs/text",
        },
      },
    },
  },
};

export default schema;
