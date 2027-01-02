"""只接受服务端委派的管理身份，评测写入和在线事件各自使用独立入口。"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field, model_validator

from . import incidents, maintenance
from . import ops_queries as queries
from . import repository as repo
from .contracts import Contract, Edit, MemoryType, Source, Write
from .governance import WS, emit, lock, scrub

router = APIRouter(prefix="/internal/v1/memory/ops")
Reason = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")]
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00]+$")]
Code = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
Count = Annotated[int, Field(strict=True, ge=0, le=10000000)]
Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


def identity(req, role="workspace_admin"):
    if req.headers.getlist("X-Compass-Memory-Role") != [role]:
        raise HTTPException(403, "forbidden")
    return req.state.scope


class Filters(Contract):
    status: Literal["active", "expired", "superseded", "conflict", "all"] = "active"
    tier: Literal["", "mid_term", "long_term"] = ""
    memory_type: MemoryType | Literal[""] = ""
    scope_level: Literal["", "user", "workspace"] = ""
    source_type: Source | Literal[""] = ""
    dormant: bool = False
    q: str = Field("", max_length=200, pattern=r"^[^\x00]*$")
    sort: Literal["recorded", "hits", "confidence"] = "recorded"
    cursor: int = Field(0, ge=0, le=1000000)
    limit: int = Field(30, ge=1, le=100)


class AdminItem(Contract):
    memory_type: MemoryType
    scope_level: Literal["workspace", "user"]
    content: str = Field(min_length=1, max_length=500, pattern=r"^[^\x00]+$")
    entity_tags: list[Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[^\x00]+$")]] = (
        Field(default_factory=list, max_length=8)
    )
    valid_days: int | None = Field(None, ge=1, le=3650)


class Purge(Contract):
    idempotency_key: Identifier
    reason: Reason


class Batch(Purge):
    source_run_id: Identifier


class Rollback(Contract):
    reason: Reason


class Tasks(Contract):
    tasks: list[Literal["expire", "sync_hits", "consolidate", "diagnose"]] = Field(
        min_length=1, max_length=4
    )


class Review(Contract):
    decision: Literal["confirm", "dismiss"]
    root_cause: Literal["extract", "recall", "apply", "evolve", "security"] | None = None
    action_kind: Literal["patch_memory", "backfill_embedding", "purge_or_quarantine"] | None = None
    proposal_json: Edit = Field(default_factory=lambda: Edit.model_validate({}))
    todo_action: Reason | None = None


class Authorize(Contract):
    comment: Reason


class Close(Contract):
    note: Reason


class Replay(Contract):
    mode: Literal["baseline", "candidate"]


class Metrics(Contract):
    hit_ids: list[UUID] = Field(default_factory=list, max_length=30)
    tokens: Count | None = None
    count: Count | None = None
    confidence: float | None = Field(None, ge=0, le=1)
    channel_hits: dict[Literal["exact", "lexical", "tag", "vector"], Count] | None = None
    channel: Code | None = None
    cache_hit: bool | None = None
    recent_count: Count | None = None


class Event(Contract):
    stage: Literal["preload", "search", "apply", "extract"]
    event_type: Code
    event_key: Identifier
    run_id: Identifier
    memory_id: UUID | None = None
    outcome: Literal["ok", "skipped", "degraded", "rejected", "error"]
    reason_code: Code | None = None
    latency_ms: Count | None = None
    payload_json: Metrics = Field(default_factory=lambda: Metrics.model_validate({}))


class Events(Contract):
    events: list[Event] = Field(min_length=1, max_length=50)


class Evaluation(Contract):
    suite_kind: Literal["baseline_100", "rolling_30d", "three_way", "redteam"]
    version_label: str = Field(min_length=1, max_length=100)
    mdrr_total: int = Field(ge=1, le=1000000)
    mdrr_failed: Count
    mbvg_score: float = Field(ge=-100, le=100)
    blind_distribution_json: dict[Literal["win", "tie", "loss"], Count]
    blind_samples_json: list[dict[str, str]] = Field(max_length=30)
    stage_diagnostics_json: dict[Code, Percent]
    scorecard_json: dict[Code, dict[Code, float | None]]
    redteam_results_json: dict[Code, dict[Code, bool]]
    missed_alias_ids: list[UUID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def verify_scores(self):
        dist = self.blind_distribution_json
        if (
            self.mdrr_failed > self.mdrr_total
            or set(dist) != {"win", "tie", "loss"}
            or (
                sum(dist.values()) != self.mdrr_total
                or abs(100 * (dist["win"] - dist["loss"]) / self.mdrr_total - self.mbvg_score)
                > 0.01
            )
        ):
            raise ValueError("分母或盲评不一致")
        return self


@router.get("/overview")
def overview(
    request: Request,
    series: Literal["baseline_100", "rolling_30d"] = "baseline_100",
    days: int = Query(30, ge=7, le=90),
):
    s = identity(request)
    with repo.connect() as db:
        return queries.overview(db, s, series, days)


@router.get("/items")
def items(request: Request, filters: Annotated[Filters, Query()]):
    s = identity(request)
    with repo.connect() as db:
        return queries.items(db, s, filters)


@router.get("/items/{item_id}")
def item(request: Request, item_id: UUID):
    s = identity(request)
    with repo.connect() as db:
        return queries.detail(db, s, item_id)


@router.post("/items")
def create(request: Request, body: AdminItem):
    s = identity(request)
    if body.memory_type in repo.MID_TERM and not body.valid_days:
        raise HTTPException(422, "validity_required")
    return repo.save(
        s,
        Write(**body.model_dump(exclude={"scope_level"}), source_type="manual_ui"),
        shared=body.scope_level == "workspace",
    )


@router.patch("/items/{item_id}")
def edit(request: Request, item_id: UUID, body: Edit):
    return repo.update_item(identity(request), item_id, body, admin=True)


@router.post("/items/{item_id}/purge")
def purge(request: Request, item_id: UUID, body: Purge):
    s = identity(request)
    with repo.connect() as db:
        return scrub(db, s, item_id, body.idempotency_key, body.reason)


@router.post("/quarantine")
def quarantine(request: Request, body: Batch):
    s = identity(request)
    with repo.connect() as db:
        return scrub(db, s, body.source_run_id, body.idempotency_key, body.reason, batch=True)


@router.get("/receipts/{code}")
def receipt(request: Request, code: str):
    s = identity(request)
    with repo.connect() as db:
        row = db.execute(
            f"""SELECT * FROM memory_deletion_receipts
          WHERE {WS} AND receipt_code=%(code)s""",
            {**s, "code": code},
        ).fetchone()
        if not row:
            raise HTTPException(404, "receipt_not_found")
        return row


@router.post("/consolidations/{run_id}/rollback")
def rollback(request: Request, run_id: UUID, body: Rollback):
    s = identity(request)
    with repo.connect() as db:
        return maintenance.rollback(db, s, run_id)


@router.post("/maintenance/run")
def run(request: Request, body: Tasks):
    s = identity(request)
    with repo.connect() as db:
        return maintenance.maintain(db, s, body.tasks)


@router.get("/trace/summary")
def trace(request: Request, window_minutes: int = Query(60, ge=1, le=1440)):
    s = identity(request)
    with repo.connect() as db:
        return queries.trace(db, s, window_minutes)


@router.get("/trace/runs/{run_id}")
def replay_trace(request: Request, run_id: Identifier):
    s = identity(request)
    with repo.connect() as db:
        return queries.trace(db, s, run=run_id)


@router.post("/audit/events")
def audit(request: Request, body: Events):
    s = identity(request, "agent")
    with repo.connect() as db:
        for e in body.events:
            data = e.model_dump(exclude={"payload_json"})
            payload = e.payload_json.model_dump(mode="json", exclude_none=True)
            if not emit(db, s, **data, payload_json=payload):
                continue
            if e.reason_code in ("poison_blocked", "residue_detected"):
                incidents.signal(db, s, "security", e.memory_id, e.run_id)
            if (
                e.reason_code == "contradiction"
                and e.memory_id
                and (e.payload_json.confidence or 0) >= 0.72
            ):
                marked = db.execute(
                    f"""UPDATE memory_items SET conflict_state='suspected'
                    WHERE {WS} AND id=%(item)s AND status='active' AND conflict_state='none'
                    AND (scope_level='workspace' OR user_id=%(user)s)""",
                    {**s, "item": e.memory_id},
                )
                if marked.rowcount:
                    incidents.signal(db, s, "conflict", e.memory_id, e.run_id)
        return {"accepted": len(body.events)}


@router.get("/incidents")
def issues(request: Request, phase: str = "", severity: str = "", root_cause: str = ""):
    s = identity(request)
    with repo.connect() as db:
        return queries.incidents(db, s, phase, severity, root_cause)


def transition(request, iid, action, body):
    s = identity(request)
    with repo.connect() as db:
        return incidents.decide(db, s, iid, action, body)


@router.post("/incidents/{iid}/review")
def review(request: Request, iid: UUID, body: Review):
    return transition(request, iid, "review", body)


@router.post("/incidents/{iid}/authorize")
def authorize(request: Request, iid: UUID, body: Authorize):
    return transition(request, iid, "authorize", body)


@router.post("/incidents/{iid}/replay")
def replay(request: Request, iid: UUID, body: Replay):
    return transition(request, iid, "replay", body)


@router.post("/incidents/{iid}/close")
def close(request: Request, iid: UUID, body: Close):
    return transition(request, iid, "close", body)


@router.get("/evals")
def evals(request: Request):
    s = identity(request)
    with repo.connect() as db:
        return {
            "runs": db.execute(
                f"""SELECT * FROM memory_eval_runs WHERE {WS}
            ORDER BY created_at DESC LIMIT 60""",
                s,
            ).fetchall()
        }


@router.post("/evals")
def upload(request: Request, body: Evaluation):
    from psycopg.types.json import Jsonb

    s = identity(request, "evaluation_writer")
    with repo.connect() as db:
        lock(db, s)
        p = body.model_dump(exclude={"missed_alias_ids"})
        for name, value in p.items():
            if name.endswith("_json"):
                p[name] = Jsonb(value)
        for target in body.missed_alias_ids:
            if db.execute(
                f"""SELECT id FROM memory_items WHERE {WS}
                AND id=%(id)s AND memory_type='entity_alias' AND status='active'""",
                {**s, "id": target},
            ).fetchone():
                incidents.signal(db, s, "missed_alias", target)
        return db.execute(
            """INSERT INTO memory_eval_runs(tenant_id,workspace_id,suite_kind,version_label,
            mdrr_total,mdrr_failed,mbvg_score,blind_distribution_json,blind_samples_json,
            stage_diagnostics_json,scorecard_json,redteam_results_json)
            VALUES (%(tenant)s,%(workspace)s,%(suite_kind)s,%(version_label)s,
            %(mdrr_total)s,%(mdrr_failed)s,%(mbvg_score)s,%(blind_distribution_json)s,
            %(blind_samples_json)s,%(stage_diagnostics_json)s,%(scorecard_json)s,
            %(redteam_results_json)s) RETURNING id""",
            {**s, **p},
        ).fetchone()
