"""Sample one user command and only its explicit Goal continuations."""

import asyncio
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from threading import BoundedSemaphore
from uuid import UUID

from sqlalchemy import String, and_, cast, or_, select, text, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from compass_agent import schemas as dto
from compass_agent.context_ops.entities import ContextDecisionSummary
from compass_agent.dashboards.entities import DashboardAsset
from compass_agent.evalops.capture import GOAL_PREFIX
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import AgentCommand, AgentGoal, AgentRun, AgentSession
from compass_agent.runtime.message_reader import decode_cursor, encode_cursor
from compass_agent.runtime.private_state import digest
from compass_agent.runtime.store import TERMINAL

# Keep sampling work off the Run executor. A canceled HTTP coroutine can leave its
# database thread running. The physical future owns its slot until the thread exits.
_READS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="evalops-read")
_SLOTS = BoundedSemaphore(2)


async def read(method, *args):
    if not _SLOTS.acquire(blocking=False):
        raise ModelError("unavailable", 503)
    try:
        future = _READS.submit(method, *args)
    except RuntimeError as exc:
        _SLOTS.release()
        raise ModelError("unavailable", 503) from exc
    future.add_done_callback(lambda _: _SLOTS.release())
    try:
        return await asyncio.wrap_future(future)
    except SQLAlchemyError as exc:
        raise ModelError("unavailable", 503) from exc


def question_for(command, submission):
    question = command.get("question")
    if not isinstance(question, str) or not question.strip():
        return None
    if submission.get("input_mode") == "manual_goal":
        if submission.get("goal_prefix") != GOAL_PREFIX or not question.startswith(GOAL_PREFIX):
            return None
        question = question.removeprefix(GOAL_PREFIX)
    elif not submission and question.startswith(GOAL_PREFIX):
        return None
    return question if question.strip() else None


@dataclass
class Task:
    runs: list
    goal: AgentGoal | None
    scene: str | None
    boards: list
    reason: str | None
    receipt_times: dict[tuple[UUID, str], datetime] = field(default_factory=dict)

    @property
    def root(self):
        return self.runs[0]

    @property
    def ids(self):
        return [r.id for r in self.runs]

    @property
    def revision(self):
        return digest(
            {
                "runs": [[str(r.id), r.version, r.projected_seq] for r in self.runs],
                "goal": self.goal.revision if self.goal else None,
                "boards": sorted((str(row.id), row.status) for row in self.boards),
                "scene": self.scene,
            }
        )

    def summary(self):
        root, last = self.root, self.runs[-1]
        question = question_for(root.command or {}, root.submission or {})
        return dto.EvalRun(
            run_id=root.id,
            question=question,
            scene_id=self.scene,
            ended_at=last.finished_at,
            status=last.status,
            reason=self.reason if question else "缺少原始问题，请选择其他任务。",
        )


def group_task(root, following, goals, scenes, dashboards):
    runs = [root]
    goal_id = (root.goal or {}).get("goalId")
    goal = goals.get((root.session_id, goal_id))
    reason = None
    if root.goal and (not goal or root.goal.get("round") is not None):
        reason = "任务关系不完整，请重新选择。"
    if goal_id:
        for row in following:
            if row.ordinal <= root.ordinal:
                continue
            if row.kind != "goal_submit":
                break
            link = row.goal or {}
            if (
                link.get("goalId") != goal_id
                or not link.get("round")
                or row.ordinal != runs[-1].ordinal + 1
            ):
                reason = "续轮归属不明确，请重新选择。"
                break
            runs.append(row)
    if goal and goal.status not in {"completed", "canceled"}:
        reason = "目标仍未结算，请在完成或结束目标后重试。"
    if any(row.status not in TERMINAL or row.projected != row.status for row in runs):
        reason = "运行仍在进行或结果尚未就绪，请稍后重试。"
    boards = [board for run in runs for board in dashboards.get(run.id, ())]
    return Task(runs, goal, scenes.get(root.id), boards, reason)


class Sources:
    def __init__(self, runtime, context):
        self.runtime = runtime
        self.context = context
        self.scope = context.scope

    @contextmanager
    def snapshot(self):
        with (
            self.runtime.store.engine.connect().execution_options(
                isolation_level="REPEATABLE READ"
            ) as connection,
            Session(connection) as tx,
        ):
            tx.execute(text("SET TRANSACTION READ ONLY"))
            tx.execute(text("SET LOCAL statement_timeout = '3s'"))
            yield tx

    def scope_filter(self, table):
        return (
            table.tenant_id == self.scope.tenant_id,
            table.workspace_id == self.scope.workspace_id,
        )

    def query(self, *, root=True):
        r, c, s = AgentRun, AgentCommand, AgentSession
        # Avoid loading imported history, full public views and model configuration
        # when listing runs or rechecking a page of candidate references.
        fields = [
            r.id,
            r.session_id,
            r.ordinal,
            r.status,
            r.reason_code,
            r.created_at,
            r.finished_at,
            r.version,
            r.projected_seq,
            r.public_view["run"]["status"].as_string().label("projected"),
            r.config_snapshot["goal"].label("goal"),
            c.kind,
            s.owner_user_id,
        ]
        if root:
            fields.extend(
                [
                    r.config_snapshot["command"].label("command"),
                    r.config_snapshot["submission"].label("submission"),
                ]
            )
        query = (
            select(*fields)
            .select_from(r)
            .join(s, s.id == r.session_id)
            .join(
                c,
                and_(
                    c.run_id == r.id,
                    c.request_id == r.request_id,
                    c.session_id == r.session_id,
                    c.actor_user_id == s.owner_user_id,
                ),
            )
            .where(
                *self.scope_filter(s),
                *self.scope_filter(c),
                s.deleted_at.is_(None),
                s.session_type == "chat",
            )
        )
        if root:
            query = query.where(
                c.kind == "submit", r.config_snapshot["schedule"].as_string().is_(None)
            )
        return query

    def tasks(self, tx, rows):
        if not rows:
            return []
        goals, scenes = {}, {}
        later, dashboards = defaultdict(list), defaultdict(list)
        linked = [row for row in rows if row.goal]
        ids = [r.id for r in rows]
        if linked:
            sessions = {row.session_id for row in linked}
            for item in tx.scalars(select(AgentGoal).where(AgentGoal.session_id.in_(sessions))):
                goals[item.session_id, str(item.id)] = item
            # A new user question starts a fresh task, including within the same Goal.
            for row in tx.execute(
                self.query(root=False)
                .where(
                    AgentRun.session_id.in_(sessions),
                    AgentRun.ordinal > min(r.ordinal for r in linked),
                )
                .order_by(AgentRun.ordinal)
            ):
                later[row.session_id].append(row)
                if row.kind == "goal_submit":
                    ids.append(row.id)
        summary = ContextDecisionSummary
        for rid, scene in tx.execute(
            select(summary.run_id, summary.scene_id)
            .where(
                *self.scope_filter(summary),
                summary.run_id.in_(ids),
                summary.scene_id != "unclassified",
            )
            .order_by(summary.created_at, summary.id)
        ):
            scenes.setdefault(rid, scene)
        d = DashboardAsset
        for board in tx.execute(
            select(d.source_run_id, d.status, d.id, d.published_at).where(
                *self.scope_filter(d), d.source_run_id.in_(ids)
            )
        ):
            dashboards[board.source_run_id].append(board)
        return [group_task(row, later[row.session_id], goals, scenes, dashboards) for row in rows]

    def runs(self, q, limit, cursor):
        query = self.query()
        if q:
            if "\x00" in q:
                raise ModelError("validation_failed", 422)
            query = query.where(
                or_(
                    AgentRun.config_snapshot["command"]["question"]
                    .as_string()
                    .icontains(q, autoescape=True),
                    cast(AgentRun.id, String).icontains(q, autoescape=True),
                )
            )
        if cursor:
            try:
                stamp, key = decode_cursor(cursor)
                when = datetime.fromisoformat(stamp)
                if when.tzinfo is None:
                    raise ValueError
                query = query.where(
                    tuple_(AgentRun.created_at, AgentRun.id) < tuple_(when, UUID(key))
                )
            except (AttributeError, TypeError, ValueError) as exc:
                raise ModelError("cursor_invalid", 422) from exc
        with self.snapshot() as tx:
            rows = tx.execute(
                query.order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(limit + 1)
            ).all()
            tasks = self.tasks(tx, rows[:limit])
            return dto.EvalRuns(
                items=[task.summary() for task in tasks],
                next_cursor=encode_cursor(
                    [tasks[-1].root.created_at.isoformat(), str(tasks[-1].root.id)]
                )
                if len(rows) > limit
                else None,
            )

    def one(self, tx, run_id):
        roots = tx.execute(self.query().where(AgentRun.id == run_id)).all()
        if not roots:
            raise ModelError("not_found", 404)
        return self.tasks(tx, roots)[0]

    def preview(self, run_id):
        from compass_agent.evalops.projection import source
        from compass_agent.evalops.review import hidden

        with self.snapshot() as tx:
            task = self.one(tx, run_id)
            run = task.summary()
            return task, dto.EvalPreview(
                run=run,
                source=None if run.reason else source(tx, self.runtime.store, task, run),
                review=hidden("not_collected"),
            )

    def revalidate(self, task):
        with self.snapshot() as tx:
            current = self.one(tx, task.root.id)
            if current.revision != task.revision:
                raise ModelError("version_conflict", 409)

    def availability(self, ids):
        with self.snapshot() as tx:
            rows = tx.execute(self.query().where(AgentRun.id.in_(ids))).all()
            return dto.EvalAvailability(
                items=[
                    dto.EvalAvailable(run_id=task.root.id, revision=task.revision, run_ids=task.ids)
                    for task in self.tasks(tx, rows)
                ]
            )
