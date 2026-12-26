"""受限子任务只接收已核对的委派包，每条交付按子步骤标识去重。"""

from dataclasses import dataclass, field
from uuid import UUID, uuid5

from compass_agent.context_runtime import source_access
from compass_agent.goal import ledger
from compass_agent.goal.contracts import ChildReturn
from compass_agent.runtime.entities import AgentArtifact
from compass_agent.tools.contracts import ToolRejected


@dataclass
class ChildSession:
    child_id: str
    name: str
    max_steps: int
    structured: bool = True
    evidence: set[str] = field(default_factory=set)
    returned: ChildReturn | None = None


def report_tool():
    from compass_agent.promptops.structured import enrich_definition
    from compass_agent.tools.catalog import REPORT as spec

    return enrich_definition(spec.definition(None))


def packages(journal, context, tasks):
    from compass_agent.context_runtime.pipeline import sources

    names = context.visible_names.intersection({"database_query"})
    if any(not set(t.tools) <= names for t in tasks):
        raise ToolRejected("delegation_out_of_scope")
    if not journal:
        if any(t.inputs or t.input_refs or t.connection_ids for t in tasks):
            raise ToolRejected("delegation_input_forbidden")
        return [(t.model_dump(mode="json", by_alias=True), None) for t in tasks]
    store = journal.store
    with store.transaction() as tx:
        _, run = store.lock(tx, journal.run_id, context.trusted)
        store.require_epoch(run, journal.epoch)
        available = set(sources(tx, context.trusted.scope))
        if context.allowed_connections is not None:
            available.intersection_update(context.allowed_connections)
        goal = ledger.resolve(tx, run)
        visible = (
            ledger.visible(store, context.trusted, ledger.read(store, tx, goal), journal.epoch)
            if goal
            else {}
        )
        result = []
        for i, t in enumerate(tasks):
            if not set(t.connection_ids) <= available or (t.connection_ids and not names):
                raise ToolRejected("delegation_out_of_scope")
            key = f"delegation:{context.step_id}:{context.call_id}:{i}"
            # 恢复使用已冻结的任务包，并再次复核其来源，避免引用更新造成重放漂移。
            original = source_access.read_private(store, tx, run.id, key)
            if original:
                if not source_access.allows(
                    store, context.trusted, original["refs"], epoch=journal.epoch
                ):
                    raise ToolRejected("delegation_input_forbidden")
                data = original["payload"]
            else:
                data = t.model_dump(mode="json", by_alias=True)
                from compass_agent.goal.contracts import InputRef

                refs = []
                inputs = list(t.inputs)
                for identifier in t.input_refs:
                    # 只在本次 Run、当前账本或其产物中解析，随后沿用来源复核。
                    if source_access.read_private(store, tx, run.id, "goal-evidence:" + identifier):
                        kind = "evidence"
                    elif identifier in visible:
                        kind = "ledger"
                    else:
                        kind = "artifact"
                    inputs.append(InputRef(kind=kind, id=identifier))
                data["inputs"] = [v.model_dump() for v in inputs]
                for spec, item in zip(inputs, data["inputs"], strict=True):
                    if spec.kind == "ledger":
                        entry = visible.get(spec.id)
                        if not entry or entry.row.status == "stale":
                            raise ToolRejected("delegation_input_forbidden")
                        body = entry.body
                    elif spec.kind == "evidence":
                        body = ledger.evidence(store, tx, run, [spec.id], context.trusted)[0]
                    else:
                        try:
                            artifact = tx.get(AgentArtifact, UUID(spec.id))
                        except ValueError:
                            artifact = None
                        if not artifact or artifact.run_id != run.id:
                            raise ToolRejected("delegation_input_forbidden")
                        body = {
                            "title": artifact.name,
                            "sha256": artifact.sha256,
                            "sourceRefs": source_access.assistant_message(tx, run.id).source_refs
                            or [],
                        }
                    refs.extend(body.get("sourceRefs", []))
                    item["content"] = {
                        k: body[k]
                        for k in ("title", "text", "value", "unit", "result", "sha256")
                        if k in body
                    }
                if not source_access.allows(store, context.trusted, refs, epoch=journal.epoch):
                    raise ToolRejected("delegation_input_forbidden")
                if source_access.record_sources_locked(store, tx, run, refs, journal.epoch):
                    journal.invalidate_replay_checks()
                source_access.save_private(
                    store, tx, run, key, {"payload": data, "refs": refs}, refs
                )
            # 不能用空列表的真假值回退到全部连接，否则父任务显式收窄的权限会丢失。
            connections = t.connection_ids if "connection_ids" in t.model_fields_set else available
            result.append((data, frozenset(connections)))
        return result


def delivery(child, answer, reason):
    result = child.returned
    if not result and reason == "natural_end":
        result = ChildReturn(
            status="partial",
            summary=answer[:1000] or "未交回结论",
            gaps=["子任务未按契约返回结构化结果"],
        )
    rejected = set()
    if result:
        findings = []
        for finding in result.findings:
            ids = set(finding.evidence_ids)
            rejected.update(ids - child.evidence)
            findings.append(
                finding.model_copy(update={"evidence_ids": sorted(ids & child.evidence)})
            )
        # 当前只读工具不能生成文件，模型自行填写的产物句柄一律不交给父任务。
        result = result.model_copy(update={"findings": findings, "artifact_refs": []})
    return {
        "deliveryId": str(uuid5(UUID(child.child_id), "delivery")),
        "childRunId": child.child_id,
        "status": result.status if result else "failed",
        "answer": answer,
        "reason": reason,
        "evidenceIds": sorted(child.evidence),
        "rejectedEvidenceIds": sorted(rejected),
        "result": result.model_dump(mode="json", by_alias=True) if result else None,
    }


def merge(journal, context, child, value):
    if not journal or not getattr(journal, "goal_bound", False):
        return
    store = journal.store
    with store.transaction() as tx:
        _, run = store.lock(tx, journal.run_id, context.trusted)
        store.require_epoch(run, journal.epoch)
        goal = ledger.resolve(tx, run)
        if not goal or goal.status != "active":
            return
        entries = ledger.read(store, tx, goal)
        key = "delivery:" + child.child_id
        if key in entries:
            return
        evidence = ledger.evidence(store, tx, run, value["evidenceIds"], context.trusted)
        message = source_access.assistant_message(tx, run.id)
        derived = message.source_refs or [] if message else []
        ledger.write(
            store,
            tx,
            goal,
            entries,
            key,
            "delivery",
            "done",
            {
                "title": child.name,
                "result": value,
                "sourceRefs": ledger.references(evidence) or derived,
            },
        )
        for i, f in enumerate((value.get("result") or {}).get("findings", [])):
            if not f["evidenceIds"]:
                continue
            records = ledger.evidence(store, tx, run, f["evidenceIds"], context.trusted)
            ledger.conclusion(
                store,
                tx,
                goal,
                entries,
                f"child:{child.child_id}:{i}",
                {
                    **f,
                    "title": f["statement"],
                    "sourceRefs": ledger.references(records),
                    "dependsOn": [key],
                },
            )
