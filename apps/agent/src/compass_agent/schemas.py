from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator


class StrictModel(BaseModel):
    """Public DTO base: unknown fields are rejected at every boundary."""

    model_config = ConfigDict(extra="forbid")


class Health(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok"] = "ok"
    service: Literal["compass-agent"] = "compass-agent"


class DemoOverview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1"] = "1"
    source: Literal["synthetic-fixture"] = "synthetic-fixture"
    currency: Literal["CNY"] = "CNY"
    start_date: date
    end_date: date
    revenue_minor: int = Field(ge=0)
    orders: int = Field(ge=0)
    days: int = Field(ge=1)


class PlatformScope(StrictModel):
    kind: Literal["platform"]


class TenantScope(StrictModel):
    kind: Literal["tenant"]
    tenant_id: UUID
    workspace_id: UUID


class TrustedContext(StrictModel):
    actor_user_id: UUID
    scope: Annotated[PlatformScope | TenantScope, Field(discriminator="kind")]
    purpose: Literal["manage", "test", "chat", "module_read"]


class Capability(StrictModel):
    state: Literal["supported", "unsupported", "unknown"]
    reason: str = ""


class ModelCapabilities(StrictModel):
    sync: Capability
    stream: Capability
    tools: Capability
    thinking: Capability
    json_output: Capability
    schema_output: Capability
    reasoning_efforts: list[str] = Field(default_factory=list)


class CatalogItem(StrictModel):
    id: str
    vendor: str
    api_model: str
    kind: Literal["llm", "decision", "unsupported"]
    adapter_supported: bool
    chat_supported: bool = False
    source: Literal["litellm", "project_verified", "systemone"]
    base_url: str | None = None
    capabilities: ModelCapabilities


class CatalogPage(StrictModel):
    items: list[CatalogItem]
    total: int
    page: int
    page_size: int
    sdk_version: str


class ProviderCreate(StrictModel):
    operation_id: UUID
    catalog_id: str = Field(min_length=1, max_length=200)
    api_model: str = Field(min_length=1, max_length=200)
    alias: str = Field(min_length=1, max_length=80)
    base_url: str = Field(default="", max_length=2048)
    api_key: str = Field(default="", max_length=4096, repr=False)
    connection_params: dict | None = Field(default=None, repr=False)
    enabled: bool = False
    chat_visible: bool = False


class ProviderPatch(StrictModel):
    operation_id: UUID
    expected_version: int = Field(ge=1)
    catalog_id: str | None = Field(default=None, min_length=1, max_length=200)
    api_model: str | None = Field(default=None, min_length=1, max_length=200)
    alias: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, min_length=1, max_length=4096, repr=False)
    connection_params: dict | None = Field(default=None, repr=False)
    enabled: bool | None = None
    chat_visible: bool | None = None


class SavedProvider(StrictModel):
    provider_id: UUID
    version: int
    operation_id: UUID


class TestSummary(StrictModel):
    call_id: UUID
    status: str
    binding_version: int
    started_at: datetime
    capabilities: list[str] = Field(default_factory=list)
    stale: bool = False


class ProviderView(StrictModel):
    id: UUID
    catalog_id: str
    vendor: str
    api_model: str
    alias: str
    kind: Literal["llm", "decision"]
    base_url: str
    has_api_key: bool
    has_connection_params: bool = False
    enabled: bool
    chat_visible: bool
    chat_supported: bool
    version: int
    binding_version: int
    capabilities: ModelCapabilities
    latest_test: TestSummary | None = None
    created_at: datetime
    updated_at: datetime


class ProviderPage(StrictModel):
    items: list[ProviderView]
    total: int
    page: int
    page_size: int


class AvailableModel(StrictModel):
    id: UUID
    alias: str
    api_model: str
    kind: Literal["llm"]
    capabilities: ModelCapabilities


class AvailableModels(StrictModel):
    items: list[AvailableModel]


class ModelChangeView(StrictModel):
    operation_id: UUID
    provider_id: UUID
    actor_user_id: UUID
    before_version: int | None
    after_version: int
    changed_fields: list[str]
    created_at: datetime


class ModelChangePage(StrictModel):
    items: list[ModelChangeView]
    total: int
    page: int
    page_size: int


class ToolFunction(StrictModel):
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")
    description: str = Field(default="", max_length=2000)
    parameters: dict = Field(default_factory=lambda: {"type": "object", "properties": {}})


class ToolDefinition(StrictModel):
    type: Literal["function"] = "function"
    function: ToolFunction


class ToolCallFunction(StrictModel):
    name: str
    arguments: str


class ToolCall(StrictModel):
    id: str = Field(min_length=1, max_length=200)
    type: Literal["function"] = "function"
    function: ToolCallFunction


class ChatMessage(StrictModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None

    @model_validator(mode="after")
    def validate_role_fields(self):
        if self.role == "tool" and (not self.tool_call_id or self.content is None):
            raise ValueError("tool message requires content and tool_call_id")
        if self.role != "tool" and self.tool_call_id is not None:
            raise ValueError("tool_call_id requires tool role")
        if self.tool_calls and self.role != "assistant":
            raise ValueError("tool_calls requires assistant role")
        if self.content is None and not self.tool_calls:
            raise ValueError("message requires content or tool calls")
        return self


class GenerateInput(StrictModel):
    kind: Literal["generate"] = "generate"
    messages: list[ChatMessage] = Field(min_length=1, max_length=64)
    stream: bool = False
    thinking: bool = False
    reasoning_effort: Literal["low", "medium", "high", "max"] | None = None
    tools: list[ToolDefinition] = Field(default_factory=list, max_length=16)
    output_format: Literal["text", "json", "schema"] = "text"
    output_schema: dict | None = None
    max_tokens: int = Field(default=8192, ge=1, le=32768)
    continuation_token: str | None = Field(default=None, max_length=1048576, repr=False)

    @model_validator(mode="after")
    def validate_options(self):
        if not self.thinking and self.reasoning_effort is not None:
            raise ValueError("reasoning_effort requires thinking")
        if (self.output_format == "schema") != (self.output_schema is not None):
            raise ValueError("output_schema is required only for schema mode")
        return self


class DecisionQuestion(StrictModel):
    type: Literal["choice", "noul", "score"]
    instructions: str | dict | list = ""
    criteria: dict[str, str | dict | list | None] | list[str | dict | list] | None = None

    @model_validator(mode="after")
    def validate_criteria(self):
        if self.type == "choice" and (
            not isinstance(self.criteria, dict) or not 1 <= len(self.criteria) <= 255
        ):
            raise ValueError("choice requires 1..255 named criteria")
        if self.type == "score" and (
            not isinstance(self.criteria, list) or not 2 <= len(self.criteria) <= 255
        ):
            raise ValueError("score requires 2..255 ordered criteria")
        if (
            self.type == "noul"
            and self.criteria is not None
            and (not isinstance(self.criteria, dict) or set(self.criteria) != {"true", "false"})
        ):
            raise ValueError("noul criteria must contain true and false")
        return self


class DecisionInput(StrictModel):
    kind: Literal["decision"] = "decision"
    state: str | dict | list
    questions: dict[str, DecisionQuestion] = Field(min_length=1, max_length=16)
    stream: Literal[False] = False


class TestCallInput(StrictModel):
    call_id: UUID
    input: Annotated[GenerateInput | DecisionInput, Field(discriminator="kind")]


class MainModelSelection(StrictModel):
    mode: Literal["fixed", "auto"]
    provider_id: UUID | None = None

    @model_validator(mode="after")
    def validate_selection(self):
        if (self.mode == "fixed") != (self.provider_id is not None):
            raise ValueError("fixed requires provider_id; auto must omit it")
        return self


class ChatCallInput(StrictModel):
    call_id: UUID
    provider_id: UUID | None = None
    main_model: MainModelSelection | None = None
    input: GenerateInput

    @model_validator(mode="after")
    def validate_selection(self):
        if (self.provider_id is None) == (self.main_model is None):
            raise ValueError("provide either provider_id or main_model")
        return self

    def selection(self) -> MainModelSelection:
        return self.main_model or MainModelSelection(mode="fixed", provider_id=self.provider_id)


class ModelUsage(StrictModel):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)


class OutputValidation(StrictModel):
    status: Literal["not_requested", "valid", "invalid"] = "not_requested"
    mode: Literal["text", "json", "schema", "decision"] = "text"
    paths: list[str] = Field(default_factory=list)


class AttemptSummary(StrictModel):
    attempt_id: UUID
    number: int = Field(ge=1, le=2)
    provider_id: UUID
    config_version: int
    binding_version: int
    started_at: datetime
    duration_ms: int = Field(ge=0)
    status: Literal["completed", "failed", "canceled", "incomplete"]
    error_code: str | None = None
    upstream_request_id: str | None = None
    upstream_outcome_unknown: bool = False
    sent: bool
    cleanup_confirmed: bool
    usage: ModelUsage


class ExecutionSummary(StrictModel):
    version: Literal[1] = 1
    max_attempts: Literal[1, 2]
    queue_wait_ms: int = Field(ge=0)
    stop_reason: Literal[
        "completed",
        "non_retryable",
        "attempts_exhausted",
        "deadline_exceeded",
        "canceled",
        "overloaded",
        "cleanup_unconfirmed",
    ]
    attempts: list[AttemptSummary] = Field(default_factory=list, max_length=2)


class DecisionAnswer(StrictModel):
    type: Literal["choice", "noul", "score"]
    choice: str | None = None
    noul: float | None = Field(default=None, ge=0, le=1)
    score: float | None = None
    probabilities: dict[str, float] | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    legend: dict[str, str | dict | list] | None = None


class CallOutcome(StrictModel):
    call_id: UUID
    provider_id: UUID
    config_version: int
    status: Literal["completed", "failed", "canceled", "incomplete"]
    duration_ms: int
    usage: ModelUsage = Field(default_factory=ModelUsage)
    error_code: str | None = None
    upstream_outcome_unknown: bool = False
    requested_model: str
    response_model: str | None = None
    upstream_request_id: str | None = None
    finish_reason: str | None = None
    validation: OutputValidation = Field(default_factory=OutputValidation)
    execution: ExecutionSummary | None = None


class CallResponse(CallOutcome):
    kind: Literal["generate", "decision"]
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    answers: dict[str, DecisionAnswer] | None = None
    continuation_token: str | None = Field(default=None, repr=False)


class Intent(StrictModel):
    category_id: str = Field(max_length=80)
    scene_id: str = Field(max_length=20)


class RoutingFeatures(StrictModel):
    task_type: str = Field(min_length=1, max_length=80)
    difficulty: Literal["L1", "L2", "L3", "undetermined"]
    response_mode: Literal["answer", "clarify", "refuse", "handoff"]
    required_capabilities: list[str] = Field(default_factory=list, max_length=8)


class ModelRoute(StrictModel):
    mode: Literal["fixed", "auto"]
    provider_id: UUID
    model: str
    reason: str
    dictionary_version: str
    routing_version: str


class RoutingMetrics(StrictModel):
    classifier_source: Literal["jev", "flash"] | None = None
    fallback_reason: str | None = None
    classification_calls: list[CallOutcome] = Field(default_factory=list, max_length=2)
    duration_ms: int = 0
    usage_complete: bool = False


class RoutedCallResponse(StrictModel):
    call_id: UUID
    status: Literal["completed", "failed", "canceled", "incomplete"]
    error_code: str | None = None
    intent: Intent | None = None
    features: RoutingFeatures | None = None
    routing: ModelRoute | None = None
    result: CallResponse | None = None
    metrics: RoutingMetrics = Field(default_factory=RoutingMetrics)


class CallRecordView(StrictModel):
    call_id: UUID
    provider_id: UUID
    config_version: int
    binding_version: int
    purpose: Literal["test", "chat"]
    status: Literal["running", "completed", "failed", "canceled", "incomplete"]
    requested_model: str
    response_model: str | None
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    usage: ModelUsage
    error_code: str | None
    upstream_outcome_unknown: bool
    execution: ExecutionSummary | None = None


class StartEvent(StrictModel):
    type: Literal["start"] = "start"
    call_id: UUID
    provider_id: UUID
    config_version: int


class TextDeltaEvent(StrictModel):
    type: Literal["text_delta"] = "text_delta"
    call_id: UUID
    text: str


class ToolDeltaEvent(StrictModel):
    type: Literal["tool_delta"] = "tool_delta"
    call_id: UUID
    index: int
    id: str | None = None
    name: str | None = None
    arguments: str = ""


class ReasoningMetaEvent(StrictModel):
    type: Literal["reasoning_meta"] = "reasoning_meta"
    call_id: UUID
    thinking: bool
    reasoning_effort: str | None = None


class FinalEvent(CallOutcome):
    type: Literal["final"] = "final"
    continuation_token: str | None = Field(default=None, repr=False)


class ModelEvent(
    RootModel[
        Annotated[
            StartEvent | TextDeltaEvent | ToolDeltaEvent | ReasoningMetaEvent | FinalEvent,
            Field(discriminator="type"),
        ]
    ]
):
    pass


class RoutingStartEvent(StrictModel):
    type: Literal["start"] = "start"
    call_id: UUID


class ClassificationEvent(StrictModel):
    type: Literal["classification_status"] = "classification_status"
    call_id: UUID
    stage: Literal["jev", "flash"]


class RouteSelectedEvent(StrictModel):
    type: Literal["route_selected"] = "route_selected"
    call_id: UUID
    intent: Intent
    features: RoutingFeatures
    routing: ModelRoute


class RoutingFinalEvent(RoutedCallResponse):
    type: Literal["final"] = "final"


class RoutedModelEvent(
    RootModel[
        Annotated[
            RoutingStartEvent
            | ClassificationEvent
            | RouteSelectedEvent
            | TextDeltaEvent
            | ToolDeltaEvent
            | ReasoningMetaEvent
            | RoutingFinalEvent,
            Field(discriminator="type"),
        ]
    ]
):
    pass


class ModelErrorDetail(StrictModel):
    code: str
    message: str
    requestId: str
    currentVersion: int | None = None


class ModelErrorResponse(StrictModel):
    error: ModelErrorDetail


class ReliabilityScenario(StrictModel):
    id: str = Field(min_length=1, max_length=60)
    title: str
    summary: str
    expectation: str


class ReliabilityCatalog(StrictModel):
    items: list[ReliabilityScenario]
    capacity: int
    max_inflight: int
    max_calls: int
    max_seconds: int
    running: bool = False


class ReliabilityRunRequest(StrictModel):
    call_id: UUID
    scenario: str = Field(min_length=1, max_length=60)


class ObservabilityStatus(StrictModel):
    """Per-process self-diagnostic; counts reset when the process restarts."""

    enabled: bool
    configured: bool
    mode: Literal["disabled", "unconfigured", "metadata", "content"]
    environment: Literal["local", "test", "staging", "production", "showcase"]
    instance_id: str = Field(min_length=1, max_length=128)
    service_name: str = Field(min_length=1, max_length=120)
    service_version: str = Field(min_length=1, max_length=60)
    sample_ratio: float = Field(ge=0, le=1)
    queue_depth: int = Field(ge=0)
    queue_capacity: int = Field(ge=0)
    dropped_spans: int = Field(ge=0)
    export_errors: int = Field(ge=0)
    last_export: Literal["never", "success", "failure"]


class ModelComparisonRow(StrictModel):
    provider_id: UUID
    model: str = Field(min_length=1, max_length=200)
    logical_count: int | None = Field(default=None, ge=0)
    completed: int | None = Field(default=None, ge=0)
    failed: int | None = Field(default=None, ge=0)
    canceled: int | None = Field(default=None, ge=0)
    incomplete: int | None = Field(default=None, ge=0)
    success_rate: float | None = Field(default=None, ge=0, le=1)
    mean_duration_ms: float | None = Field(default=None, ge=0)
    attempt_count: int | None = Field(default=None, ge=0)
    known_input_tokens: int | None = Field(default=None, ge=0)
    known_output_tokens: int | None = Field(default=None, ge=0)
    unknown_usage_attempts: int | None = Field(default=None, ge=0)
    known_estimated_usd: float | None = Field(default=None, ge=0)
    unknown_cost_attempts: int | None = Field(default=None, ge=0)
    data_state: Literal["complete", "partial", "unavailable"]


class ModelComparison(StrictModel):
    """Fixed read-only comparison; no arbitrary query shape crosses the boundary."""

    window: Literal["1h", "24h", "7d"]
    environment: Literal["local"]
    from_timestamp: datetime
    to_timestamp: datetime
    sample_ratio: float = Field(ge=0, le=1)
    data_state: Literal["complete", "partial", "unavailable"]
    rows: list[ModelComparisonRow] = Field(max_length=2)


class ShowcaseAttempt(StrictModel):
    number: int = Field(ge=1, le=2)
    status: Literal["completed", "failed", "canceled", "incomplete"]
    error_code: str | None = None
    sent: bool
    cleanup_confirmed: bool
    usage: ModelUsage


class ShowcaseCall(StrictModel):
    sequence: int = Field(ge=1, le=20)
    label: str
    status: Literal["completed", "failed", "canceled", "incomplete"]
    stop_reason: str
    attempts: list[ShowcaseAttempt] = Field(default_factory=list, max_length=2)
    usage: ModelUsage
    preview: str = ""
    submitted: bool = False


class ShowcaseCapacity(StrictModel):
    capacity: int
    max_inflight: int
    peak_active: int
    peak_inflight: int
    quarantined: int
    remaining: int


class ShowcaseReport(StrictModel):
    call_id: UUID
    scenario: str
    simulation: Literal[True] = True
    status: Literal["completed", "failed", "canceled"]
    started_at: datetime
    duration_ms: int
    calls: list[ShowcaseCall] = Field(default_factory=list, max_length=20)
    capacity: ShowcaseCapacity
    submitted_answers: list[str] = Field(default_factory=list, max_length=20)
    note: str = ""


class ReliabilityStartEvent(StrictModel):
    type: Literal["start"] = "start"
    call_id: UUID
    scenario: str


class ReliabilityProgressEvent(StrictModel):
    type: Literal["progress"] = "progress"
    call_id: UUID
    sequence: int = Field(ge=1, le=200)
    kind: Literal["call_started", "preview", "call_finished"]
    label: str = ""
    text: str = ""
    call: ShowcaseCall | None = None


class ReliabilityFinalEvent(StrictModel):
    type: Literal["final"] = "final"
    call_id: UUID
    report: ShowcaseReport


class ReliabilityEvent(
    RootModel[
        Annotated[
            ReliabilityStartEvent | ReliabilityProgressEvent | ReliabilityFinalEvent,
            Field(discriminator="type"),
        ]
    ]
):
    pass


# -- 第 15 课：分析 Run 契约 ------------------------------------------------
# 字段统一使用 snake_case，与既有 Compass DTO 一致；BFF 与浏览器共用这些
# 定义生成的 JSON Schema。事件类型使用 "run.started" 等带点名称，便于区分
# Run 进度与旧的单次模型事件。


class AnalysisHistoryItem(StrictModel):
    """当前页面保留的一对已完成问题和最终回答。"""

    question: str = Field(min_length=1, max_length=8000)
    answer: str = Field(min_length=1, max_length=32768)


class AnalysisConstraints(StrictModel):
    """一次 Run 的轮次、期限与计划要求；省略时沿用服务端默认。"""

    plan: Literal["auto", "required"] = "auto"
    # None 表示不限制轮次/时限；仍受工具、Token、费用与停止策略约束。
    max_steps: int | None = Field(default=6, ge=1)
    timeout_seconds: int | None = Field(default=180, ge=1)


Showcase = Literal["dynamic_workflow", "budget_proposal", "weekly_review"]


class AnalysisRunStart(StrictModel):
    """BFF 传给 Agent 的启动入参；浏览器提交的租户/空间范围不会进入 Agent。"""

    request_id: UUID
    question: str = Field(min_length=1, max_length=8000)
    session_id: UUID | None = None
    history: list[AnalysisHistoryItem] = Field(default_factory=list, max_length=12)
    selection: MainModelSelection
    constraints: AnalysisConstraints = Field(default_factory=AnalysisConstraints)
    showcase: Showcase | None = None


class RunStarted(StrictModel):
    """首帧：在分类、推理和工具派发之前发出，浏览器据此拿到 Run ID。"""

    type: Literal["run.started"] = "run.started"
    status: Literal["running"] = "running"
    session_id: UUID | None = None
    model: str = ""
    tools_enabled: bool = False
    plan_mode: Literal["auto", "required"] = "auto"
    max_steps: int | None = Field(default=6, ge=1)
    timeout_seconds: int | None = Field(default=180, ge=1)


class RunFinalAnswerStarted(StrictModel):
    """明确标记最终回答阶段，客户端不能从旁白文本推断阶段切换。"""

    type: Literal["finalAnswer.started"] = "finalAnswer.started"


class RunStepStarted(StrictModel):
    """一个 Step 开始；index 从 1 开始，最多 20。"""

    type: Literal["step.started"] = "step.started"
    step_id: UUID
    index: int = Field(ge=1)
    model_call_id: UUID | None = None


class RunToolStarted(StrictModel):
    """工具调用开始；同一 tool_call_id 的卡片由后续 finished 事件更新。"""

    type: Literal["tool.started"] = "tool.started"
    step_id: UUID
    tool_call_id: str = Field(min_length=1, max_length=200)
    tool_name: str = Field(min_length=1, max_length=64)
    summary: str = ""
    arguments: str = Field(default="", max_length=2048)


class RunToolFinished(StrictModel):
    """工具调用结束；ok/empty/error 三态必须可区分。"""

    type: Literal["tool.finished"] = "tool.finished"
    step_id: UUID
    tool_call_id: str = Field(min_length=1, max_length=200)
    status: Literal["ok", "empty", "error"]
    summary: str = ""
    error_code: str | None = None
    preview: str = Field(default="", max_length=1024)


class ArtifactView(StrictModel):
    """Run-scoped registered artifact; content is bounded and may be redacted later."""

    artifact_id: UUID
    name: str = Field(min_length=1, max_length=120)
    media_type: str = Field(min_length=1, max_length=80)
    size: int = Field(ge=1, le=2 * 1024 * 1024)
    sha256: str = Field(min_length=64, max_length=64)
    step_id: UUID | None = None
    tool_call_id: str | None = Field(default=None, max_length=200)
    content_base64: str = Field(default="", max_length=4 * 1024 * 1024)


class PlanItemView(StrictModel):
    """计划中的一个事项；status 由 Runtime 维护，模型只能申请转换。"""

    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    title: str = Field(min_length=1, max_length=200)
    status: Literal["pending", "in_progress", "completed", "skipped", "failed"]
    depends_on: list[str] = Field(default_factory=list, max_length=8)
    reason: str | None = Field(default=None, max_length=400)


class PlanView(StrictModel):
    """当前 Run 的计划快照；version 0 表示尚未接受计划。"""

    version: int = Field(ge=0)
    active_id: str | None = None
    items: list[PlanItemView] = Field(default_factory=list, max_length=12)
    total: int = Field(ge=0, le=12)
    completed: int = Field(ge=0, le=12)


class PlanUpdated(StrictModel):
    """计划被接受或拒绝；拒绝时 plan 仍是上一个有效版本。"""

    type: Literal["plan.updated"] = "plan.updated"
    accepted: bool
    version: int = Field(ge=0)
    plan: PlanView | None = None
    message: str = Field(default="", max_length=400)


class VerificationFinished(StrictModel):
    """一次独立验证的结果；层级用于区分规则、结构和真实工具结果。"""

    type: Literal["verification.finished"] = "verification.finished"
    target: Literal["step", "conclusion"]
    status: Literal["ok", "failed"]
    layer: Literal["rule", "schema", "tool_result"] | None = None
    tool_call_id: str | None = None
    reason: str = Field(default="", max_length=400)
    reason_code: str | None = Field(default=None, max_length=80)


class BudgetView(StrictModel):
    """当前 Run 的预算消耗与剩余约束；只用于展示和终态诊断。"""

    steps_limit: int | None = Field(default=20, ge=0)
    steps_used: int = Field(default=0, ge=0)
    tool_calls_limit: int = Field(default=40, ge=0)
    tool_calls_used: int = Field(default=0, ge=0)
    tokens_limit: int = Field(default=160_000, ge=0)
    tokens_used: int = Field(default=0, ge=0)
    cost_micros_limit: int = Field(default=500_000, ge=0)
    cost_micros_used: int = Field(default=0, ge=0)
    unknown_usage_calls: int = Field(default=0, ge=0)


class BudgetUpdated(StrictModel):
    """预算快照；每步结算后与拒绝派发时发出。"""

    type: Literal["budget.updated"] = "budget.updated"
    budget: BudgetView


class ProductRow(StrictModel):
    """成功终态携带的商品贡献行；用于同时展示品名与 SPU 编码。"""

    spu_code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    channel_code: str = Field(min_length=1, max_length=24)
    paid_cent: int
    compare_paid_cent: int | None = None
    delta_cent: int | None = None


class VerifiedClaimView(StrictModel):
    """已通过核对的结论声明；source_query_ids 指向本 Run 的真实查询。"""

    kind: str = Field(min_length=1, max_length=40)
    source_query_ids: list[str] = Field(default_factory=list, max_length=8)
    detail: str = Field(default="", max_length=200)


class VerifiedStepView(StrictModel):
    """人工移交时保留的已验证步骤摘要。"""

    todo_id: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=200)


class WorkflowUseView(StrictModel):
    """本次 Run 实际使用的工作流来源。"""

    mode: Literal["generated", "reused", "fixed"]
    asset_id: UUID | None = None
    name: str | None = Field(default=None, max_length=80)
    definition_version: int | None = None
    entry_contract: str | None = Field(default=None, max_length=64)


class WorkflowSaveOfferView(StrictModel):
    """成功终态携带的保存邀请引用；详情由独立接口读取。"""

    draft_id: UUID
    name: str = Field(min_length=1, max_length=80)
    entry_contract: str = Field(min_length=1, max_length=64)


class WorkflowAssetView(StrictModel):
    asset_id: UUID
    name: str = Field(min_length=1, max_length=80)
    status: Literal["active", "disabled"]
    definition_version: int = 1
    runner_api_version: int = 1
    entry_contract: str = Field(min_length=1, max_length=64)
    script_source: str = Field(min_length=1, max_length=16384)
    metadata_revision: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime


class WorkflowAssetPage(StrictModel):
    items: list[WorkflowAssetView] = Field(default_factory=list, max_length=20)
    next_cursor: str | None = None


class WorkflowAssetPatch(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    status: Literal["active", "disabled"] | None = None
    metadata_revision: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_patch(self):
        if self.name is None and self.status is None:
            raise ValueError("name or status is required")
        return self


class WorkflowDraftView(StrictModel):
    draft_id: UUID
    name: str = Field(min_length=1, max_length=80)
    entry_contract: str = Field(min_length=1, max_length=64)
    script_source: str = Field(min_length=1, max_length=16384)
    args: dict
    summary: str = Field(default="", max_length=2000)
    created_at: datetime
    expires_at: datetime


class WorkflowDraftConfirm(StrictModel):
    name: str = Field(min_length=1, max_length=80)


class ProposalPeriod(StrictModel):
    start: str
    end: str


class RunProposalView(StrictModel):
    proposal_id: UUID
    revision: int = 1
    title: str = Field(min_length=1, max_length=200)
    activity: str = Field(min_length=1, max_length=120)
    adjustment_cent: int
    max_adjustment_cent: int = Field(ge=0)
    baseline: ProposalPeriod
    current: ProposalPeriod
    channel_code: str = Field(min_length=1, max_length=24)
    evidence_summary: str = Field(default="", max_length=1000)


class RunApprovalView(StrictModel):
    approval_id: UUID
    tool_name: str = Field(min_length=1, max_length=64)
    effect: Literal["read_only", "local_artifact", "external_write", "unknown"]
    arguments_preview: str = Field(default="", max_length=800)
    reason: str = Field(default="该工具需要人工批准后才能执行。", max_length=400)
    policy: Literal["approval_required"] = "approval_required"


class RunWaiting(StrictModel):
    """人工决策点；外层 Run 的唯一终态。budget proposal 与工具审批二选一。"""

    status: Literal["waiting"] = "waiting"
    run_id: UUID
    wait_id: UUID
    proposal: RunProposalView | None = None
    approval: RunApprovalView | None = None
    message: str = Field(default="等待人工决策", max_length=400)

    @model_validator(mode="after")
    def require_one(self):
        if self.proposal is None and self.approval is None:
            raise ValueError("waiting requires a proposal or approval")
        return self


class ExecutionWorkflowView(StrictModel):
    mode: Literal["generated", "reused", "fixed"]
    asset_id: UUID | None = None
    name: str | None = Field(default=None, max_length=80)
    definition_version: int | None = None


class ExecutionSubAgentView(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    child_run_id: UUID | None = None


class ExecutionSchedulingView(StrictModel):
    mode: Literal["sequential", "parallel"]
    group_id: str | None = Field(default=None, max_length=64)


class RunExecutionNode(StrictModel):
    """统一执行节点快照；同一 id 后续 revision 覆盖展示。"""

    type: Literal["execution.node"] = "execution.node"
    id: str = Field(min_length=1, max_length=80)
    parent_id: str | None = Field(default=None, max_length=80)
    revision: int = Field(ge=1)
    kind: Literal["model", "narration", "tool", "workflow", "skill", "subagent", "group"]
    status: Literal[
        "preparing",
        "running",
        "completed",
        "empty",
        "failed",
        "canceled",
        "waiting",
        "incomplete",
    ]
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=1000)
    started_at_ms: int = Field(ge=0)
    ended_at_ms: int | None = Field(default=None, ge=0)
    workflow: ExecutionWorkflowView | None = None
    subagent: ExecutionSubAgentView | None = None
    scheduling: ExecutionSchedulingView | None = None
    depends_on: list[str] = Field(default_factory=list, max_length=16)
    preview: str = Field(default="", max_length=1024)


class AnalysisFileNone(StrictModel):
    """本次 Run 没有导出候选（例如只查了渠道或闲聊）。"""

    status: Literal["none"] = "none"


class AnalysisFileUnavailable(StrictModel):
    """有导出意图但文件不可用；有效最终回答仍可提交。"""

    status: Literal["unavailable"] = "unavailable"
    reason: Literal["export_failed", "export_too_large", "no_product_result"] = "no_product_result"


class AnalysisFileReady(StrictModel):
    """随成功终态返回的一份有界 CSV；内容为 Base64。"""

    status: Literal["ready"] = "ready"
    name: str = Field(min_length=1, max_length=120)
    media_type: Literal["text/csv"] = "text/csv"
    size: int = Field(ge=1, le=131072)
    content_base64: str = Field(min_length=1, max_length=180000)


AnalysisFile = Annotated[
    AnalysisFileNone | AnalysisFileUnavailable | AnalysisFileReady,
    Field(discriminator="status"),
]


class RunCompleted(StrictModel):
    """唯一成功终态：必须带最终回答、文件状态与预算摘要。"""

    status: Literal["completed"] = "completed"
    final_answer: str = Field(min_length=1, max_length=32768)
    file: AnalysisFile
    plan: PlanView | None = None
    budget: BudgetView = Field(default_factory=BudgetView)
    products: list[ProductRow] = Field(default_factory=list, max_length=50)
    verified: list[VerifiedClaimView] = Field(default_factory=list, max_length=12)
    workflow: WorkflowUseView | None = None
    draft: WorkflowSaveOfferView | None = None
    artifacts: list[ArtifactView] = Field(default_factory=list, max_length=8)


class RunFailed(StrictModel):
    """执行失败终态；error_code 是安全枚举，stop_reason 给出可区分的停止条件。"""

    status: Literal["failed"] = "failed"
    error_code: str = Field(min_length=1, max_length=80)
    message: str = Field(default="", max_length=400)
    stop_reason: str | None = Field(default=None, max_length=80)
    plan: PlanView | None = None
    budget: BudgetView = Field(default_factory=BudgetView)


class RunHandoff(StrictModel):
    """需要人工介入：交还控制权并保留已有验证结果，不再派发模型或工具。"""

    status: Literal["handoff"] = "handoff"
    reason: Literal["manual_review"] = "manual_review"
    message: str = Field(default="", max_length=400)
    plan: PlanView | None = None
    budget: BudgetView = Field(default_factory=BudgetView)
    verified_steps: list[VerifiedStepView] = Field(default_factory=list, max_length=12)
    partial_answer: str | None = Field(default=None, max_length=32768)


class RunCanceled(StrictModel):
    """用户终止、断流或进程关闭后的唯一终止终态。"""

    status: Literal["canceled"] = "canceled"
    reason: Literal["user", "disconnect", "shutdown"] = "user"
    message: str = Field(default="", max_length=400)


class RunCleanupUnconfirmed(StrictModel):
    """无法确认执行资源已退出时返回，提示页面结果待确认。"""

    status: Literal["cleanup_unconfirmed"] = "cleanup_unconfirmed"
    # 只有已派发外部动作才有回执查询键；进程资源清理失败可留空。
    action_id: UUID | None = None
    error_code: str = Field(default="resource_cleanup_failed", min_length=1, max_length=80)
    message: str = Field(default="", max_length=400)


RunResult = Annotated[
    RunCompleted | RunFailed | RunCanceled | RunCleanupUnconfirmed | RunHandoff | RunWaiting,
    Field(discriminator="status"),
]


class RunFinished(StrictModel):
    """最后一条事件，携带唯一终态；同一次 Run 只允许出现一次。"""

    type: Literal["run.finished"] = "run.finished"
    result: RunResult


RunPacketEvent = Annotated[
    RunStarted
    | RunFinalAnswerStarted
    | RunStepStarted
    | RunToolStarted
    | RunToolFinished
    | PlanUpdated
    | VerificationFinished
    | BudgetUpdated
    | RunExecutionNode
    | RunFinished,
    Field(discriminator="type"),
]


class RunPacket(StrictModel):
    """Agent、BFF、Chat 共用的 compass.run v1 SSE 信封。"""

    protocol: Literal["compass.run"] = "compass.run"
    version: Literal[1] = 1
    request_id: UUID
    run_id: UUID
    seq: int = Field(ge=1)
    event: RunPacketEvent


class WorkerClaimRequest(StrictModel):
    worker_id: str = Field(min_length=1, max_length=120)
    boot_id: str = Field(min_length=1, max_length=120)


class WorkerLeaseGrant(StrictModel):
    job_id: UUID
    run_id: UUID
    tenant_id: UUID
    worker_id: str
    boot_id: str
    lease_token: str
    epoch: int = Field(ge=1)
    attempt_id: UUID
    attempt_no: int = Field(ge=1)
    lease_expires_at: datetime
    request_id: UUID
    question: str
    input_payload: dict
    trusted_context: dict
    checkpoint: dict | None = None
    checkpoint_version: int = 0


class WorkerClaimResponse(StrictModel):
    grant: WorkerLeaseGrant | None


class WorkerLeaseCredentials(StrictModel):
    worker_id: str = Field(min_length=1, max_length=120)
    boot_id: str = Field(min_length=1, max_length=120)
    lease_token: str = Field(min_length=32, max_length=80)
    epoch: int = Field(ge=1)


class WorkerHeartbeatResponse(StrictModel):
    lease_expires_at: datetime


class WorkerAdvanceRequest(WorkerLeaseCredentials):
    expected_checkpoint_version: int = Field(ge=0)
    event: RunPacketEvent
    checkpoint: dict


class WorkerAdvanceResponse(StrictModel):
    seq: int = Field(ge=1)
    checkpoint_version: int = Field(ge=1)


class WorkerFinishRequest(WorkerLeaseCredentials):
    result: RunResult


class WorkerActionResponse(StrictModel):
    accepted: bool


class AnalysisCancelAccepted(StrictModel):
    """202：终止已受理，原进度流稍后返回清理后的终态。"""

    run_id: UUID
    status: Literal["accepted"] = "accepted"


class AnalysisCancelAlreadyTerminal(StrictModel):
    """200：Run 已结束，返回已提交的终态，不再触发清理。"""

    run_id: UUID
    status: Literal["already_terminal"] = "already_terminal"
    terminal_status: Literal[
        "completed", "failed", "canceled", "cleanup_unconfirmed", "handoff", "waiting"
    ]


AnalysisCancelAck = RootModel[AnalysisCancelAccepted | AnalysisCancelAlreadyTerminal]


class AnalysisRunStatus(StrictModel):
    """通过 Run ID 查询已受理的任务状态；结果来自已提交快照。"""

    run_id: UUID
    request_id: UUID
    status: Literal[
        "queued", "running", "waiting", "paused", "cancelling", "completed", "failed", "canceled"
    ]
    result: RunResult | None = None


class RunTimelineEvent(StrictModel):
    action_id: UUID | None = None
    seq: int
    type: str
    recorded_at: datetime
    attempt_id: UUID | None = None
    trace_id: str | None = None
    model_call_id: UUID | None = None
    step_id: str | None = None
    tool_call_id: str | None = None
    node_id: str | None = None
    parent_node_id: str | None = None
    status: str | None = None
    error_code: str | None = None


class RunTimelineAttempt(StrictModel):
    attempt_id: UUID
    epoch: int
    status: str
    reason: Literal["initial", "lease_takeover", "resumed"]
    started_at: datetime
    ended_at: datetime | None = None
    error_code: str | None = None


class RunTimelineView(StrictModel):
    run_id: UUID
    request_id: UUID
    accepted_at: datetime
    status: str
    next_cursor: int
    attempts: list[RunTimelineAttempt]
    events: list[RunTimelineEvent]


class RunUsageView(StrictModel):
    """工作区快照，配额字段为其所在租户的共享上限。"""

    tenant_id: UUID
    workspace_id: UUID
    window_start: datetime
    sampled_at: datetime
    queued: int = Field(ge=0)
    occupied: int = Field(ge=0)
    waiting: int = Field(ge=0)
    tenant_queue_limit: int = Field(ge=1)
    tenant_concurrent_limit: int = Field(ge=1)
    first_claim_count: int = Field(ge=0)
    first_claim_mean_wait_ms: float | None = Field(default=None, ge=0)
    occupied_slot_seconds: float = Field(ge=0)
    model_calls: int = Field(ge=0)
    known_tokens: int = Field(ge=0)
    unknown_usage_calls: int = Field(ge=0)
    estimated_cost_micros: int | None = Field(default=None, ge=0)


# -- 受控 Retail 临时查数 -------------------------------------------------------


class RetailColumn(StrictModel):
    """授权范围内的一张表的字段。"""

    name: str = Field(min_length=1, max_length=63)
    data_type: str = Field(min_length=1, max_length=80)


class RetailTable(StrictModel):
    """授权范围内的一张表及其字段。"""

    name: str = Field(min_length=1, max_length=63)
    columns: list[RetailColumn] = Field(default_factory=list, max_length=80)


class RetailCatalog(StrictModel):
    """当前零售连接在绑定 schema 内可见的表与字段。"""

    schema_name: str = Field(min_length=1, max_length=63)
    release: str = Field(min_length=1, max_length=80)
    tables: list[RetailTable] = Field(default_factory=list, max_length=40)
    truncated: bool = False


class AdhocQueryRequest(StrictModel):
    """浏览器或模型提交的一条只读 SQL。"""

    sql: str = Field(min_length=1, max_length=8000)


class AdhocQueryColumn(StrictModel):
    name: str = Field(min_length=1, max_length=63)
    data_type: str = Field(min_length=1, max_length=80)


class AdhocQueryResponse(StrictModel):
    """受限单条 SELECT 的结果；行与内容都有上限。"""

    columns: list[AdhocQueryColumn] = Field(default_factory=list, max_length=32)
    rows: list[list[str]] = Field(default_factory=list, max_length=50)
    row_count: int = Field(ge=0, le=50)
    truncated: bool = False
    duration_ms: int = Field(default=0, ge=0)


class AnalysisSessionView(StrictModel):
    session_id: UUID
    title: str
    status: Literal["active", "archived"]
    last_run_status: str | None = None
    created_at: datetime
    updated_at: datetime


class AnalysisMessageView(StrictModel):
    message_id: UUID
    role: Literal["user", "assistant"]
    content: str
    sequence: int
    created_at: datetime


class AnalysisRunView(StrictModel):
    run_id: UUID
    request_id: UUID
    question: str
    status: str
    result: dict | None = None
    events: list[dict] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AnalysisSessionDetail(StrictModel):
    session: AnalysisSessionView
    messages: list[AnalysisMessageView]
    runs: list[AnalysisRunView]


class RunDecisionRequest(StrictModel):
    wait_id: UUID | None = None
    decision: Literal["approve", "reject"]


class RunDecisionView(StrictModel):
    run_id: UUID
    wait_id: UUID
    status: Literal["approved", "rejected", "expired"]
    message: str
    resume_after: int | None = Field(default=None, ge=0)
