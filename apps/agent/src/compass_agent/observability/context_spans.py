"""用上下文变量关联同一次编译和真实模型调用，避免并发 Run 串线。"""

from contextvars import ContextVar

active_projection: ContextVar[tuple | None] = ContextVar("context_projection", default=None)


def emit_context(logical):
    projection = active_projection.get()
    if not projection:
        return
    metrics, events = projection
    with logical.child(
        "compass.context.retrieve", candidate_count=metrics["candidate_count"]
    ) as span:
        span.native("type", "retriever")
    with logical.child(
        "compass.context.guardrail",
        security_blocked_count=metrics["security_blocked_count"],
        redacted_count=metrics["redacted_count"],
    ) as span:
        span.native("type", "guardrail")
        for (_, action, rule, _, trust), count in events.items():
            span.event(
                "context.guard",
                guardrail_action=action,
                guardrail_rule=rule,
                hit_count=count,
                trust_level=trust,
            )
    with logical.child("compass.context.compile", **metrics) as span:
        span.native("type", "chain")
        # 只发送固定阶段与数量，细粒度材料和正文留在授权快照内。
        for stage in ("candidate", "filtered", "ranked", "compacted", "window"):
            field = "selected_count" if stage == "window" else f"{stage}_count"
            span.event("context.funnel", funnel_stage=stage, selected_count=metrics[field])
