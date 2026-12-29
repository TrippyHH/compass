"""把只在私有卷保存的原件绑定到受管会话和已授权的数据源。"""

from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from uuid import UUID, uuid5

from compass_agent.context_runtime.source_access import (
    allows,
    read_private,
    record_sources_locked,
    save_private,
)
from compass_agent.execution_context import execution_path
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import AgentMessage, AgentSession
from compass_agent.runtime.private_state import digest
from compass_agent.tools.contracts import ToolRejected
from compass_agent.tools.result_store import REF, Spool, page

INDEX = "tool-results-v1"


def directory(store, session_id: UUID):
    root = getattr(store.source_settings, "compass_tool_result_dir", "")
    return (Path(root) if root else Path("work/tool-results")).resolve() / session_id.hex


def cleanup(store, session_id):
    folder = directory(store, session_id)
    if folder.is_dir() and not folder.is_symlink():
        for path in folder.glob("r_*.jsonl"):
            if REF.fullmatch("results/" + path.name):
                path.unlink(missing_ok=True)
        # 异常退出时临时文件可能来不及清理，只回收写入器自己创建的文件。
        for path in folder.glob(".result-*.tmp"):
            path.unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()


def history_refs(store, tx, run):
    # 只在历史本身通过授权后调用。临时凭据随 epoch 失效，不能传给下个问题。
    index = read_private(store, tx, run.id, INDEX) or {}
    return [
        ref
        for ref, item in index.items()
        if all(r.get("kind") != "transient" for r in item["sourceDeps"])
    ][-3:]


class ResultIndex:
    def __init__(self, journal, session_id):
        self.journal = journal
        self.session_id = session_id
        self.directory = directory(journal.store, session_id)

    def publish(self, context, spool: Spool, kind, count, complete, deps, columns=()):
        journal = self.journal
        store = journal.store
        run_id = journal.run_id
        if context.run_id != run_id:
            raise ToolRejected("tool_scope_denied")
        sha = spool.hasher.hexdigest()
        path = execution_path.get()
        tag = digest([path, str(context.step_id), context.call_id, sha])[:32]
        name = f"r_{run_id.hex}_{tag}.jsonl"
        ref = "results/" + name
        sources = [dict(r) for r in deps] if deps else [{"kind": "transient"}]
        for r in sources:
            if r["kind"] == "transient":
                r["epoch"] = str(journal.epoch)
        if journal.search_snapshot and any(s["kind"] in {"retail", "metadata"} for s in sources):
            pin = journal.search_snapshot
            sources.append(
                {
                    "kind": "search_source",
                    "runId": str(run_id),
                    "tenant": pin["tenantId"],
                    "workspace": pin["workspaceId"],
                    "sourceKind": "detail",
                }
            )
        manifest = {
            "ref": ref,
            "sourceRunId": str(run_id),
            "stepId": str(context.step_id),
            "toolCallId": context.call_id,
            "executionPath": path,
            "format": kind,
            "bytes": spool.size,
            "sha256": sha,
            "returnedCount": count,
            "complete": complete,
            "columns": list(columns),
            "sourceDeps": sources,
        }
        # 先原子写文件，再在租约保护下提交私有索引。提交前模型拿不到 ref。
        with store.transaction() as tx:
            session, run = store.lock(tx, run_id, context.trusted)
            store.require_epoch(run, journal.epoch)
            if session.id != self.session_id:
                raise ToolRejected("tool_scope_denied")
            index = read_private(store, tx, run.id, INDEX) or {}
            if ref in index:
                if index[ref] != manifest:
                    raise ToolRejected("result_access_denied")
                return ref
            # 即便磁盘不可写，预览仍包含源数据，历史访问也要重新核对这些权限。
            record_sources_locked(store, tx, run, sources, journal.epoch)
            try:
                spool.publish(name)
            except OSError:
                return None
            index[ref] = manifest
            row = tx.get(AgentMessage, uuid5(run.id, "context:" + INDEX))
            if row is None:
                save_private(store, tx, run, INDEX, index, None)
            else:
                row.private_content = store.private.seal(run.id, INDEX, index)
                row.revision += 1
                row.updated_at = datetime.now(UTC)
        return ref

    def _manifest(self, context, ref):
        match = REF.fullmatch(ref)
        journal = self.journal
        if not match or context.run_id != journal.run_id:
            raise ToolRejected("result_access_denied")
        store = journal.store
        source_id = UUID(hex=match[1])
        # 先查当前主体是否拥有这两个 Run，避免通过文件存在性探测别人的会话。
        current = store.read_run(journal.run_id, context.trusted)
        source = store.read_run(source_id, context.trusted)
        if current.session_id != self.session_id or source.session_id != self.session_id:
            raise ToolRejected("result_access_denied")
        if source_id != current.id and (
            source.status != "completed" or source.ordinal >= current.ordinal
        ):
            raise ToolRejected("result_access_denied")
        with store.transaction() as tx:
            session = tx.get(AgentSession, self.session_id)
            if not session or session.deleted_at or source.ordinal < session.context_start_ordinal:
                raise ToolRejected("result_access_denied")
            index = read_private(store, tx, source.id, INDEX) or {}
            info = index.get(ref)
        if not info or info["ref"] != ref or info["sourceRunId"] != str(source.id):
            raise ToolRejected("result_access_denied")
        deps = info["sourceDeps"]
        if not deps or (source_id != current.id and any(r["kind"] == "transient" for r in deps)):
            raise ToolRejected("result_access_denied")
        if not allows(store, context.trusted, deps, epoch=journal.epoch, raise_unavailable=True):
            raise ToolRejected("result_access_denied")
        return info

    def table_rows(self, context, ref, limit):
        import json

        info = self._manifest(context, ref)
        if (
            info["format"] != "table"
            or not info["complete"]
            or info["bytes"] > limit
            or info["sourceRunId"] != str(context.run_id)
        ):
            raise ToolRejected("result_access_denied")
        with (self.directory / ref.split("/")[1]).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != info["sha256"]:
                raise ToolRejected("result_unavailable")
            stream.seek(0)
            return [dict(zip(info["columns"], json.loads(line), strict=True)) for line in stream]

    def read(self, context, args):
        store = self.journal.store
        try:
            info = self._manifest(context, args["ref"])
            path = self.directory / info["ref"].split("/")[1]
            with path.open("rb") as file:
                # 校验和读取共用文件描述符，替换文件不会改变本页的数据来源。
                if file_digest(file, "sha256").hexdigest() != info["sha256"]:
                    raise ToolRejected("result_unavailable")
                file.seek(0)
                result = page(file, info, args, store.private.key.encode())
            with store.transaction() as tx:
                _, run = store.lock(tx, self.journal.run_id, context.trusted)
                record_sources_locked(store, tx, run, info["sourceDeps"], self.journal.epoch)
            return result
        except ModelError as error:
            raise ToolRejected(
                "result_unavailable" if error.status >= 500 else "result_access_denied"
            ) from None
        except (OSError, ValueError):
            raise ToolRejected("result_unavailable") from None
