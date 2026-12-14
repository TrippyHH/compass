"use client";
import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, Send } from "lucide-react";
import { Modal } from "@/components/ui/dialog";
import type {
  PromptImportChoiceInput,
  PromptImportPreview,
  PromptOpsClient,
  PromptReceipt,
  PromptReleasePreview,
  PromptReleaseTarget,
} from "./client";

/** 随包资产三向合并导入弹窗内容（每次打开独立挂载，避免陈旧草稿冲突选项残留）。 */
function ImportBundledBody({
  client,
  onClose,
  onImported,
}: {
  client: PromptOpsClient;
  onClose: () => void;
  onImported: (receipt: PromptReceipt) => Promise<void>;
}) {
  const [loading, setLoading] = useState(true);
  const [committing, setCommitting] = useState(false);
  const [preview, setPreview] = useState<PromptImportPreview | null>(null);
  const [choices, setChoices] = useState<Record<string, PromptImportChoiceInput>>({});
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void client
      .importPreview(true)
      .then((res) => {
        if (!active) return;
        setPreview(res);
        const initChoices: Record<string, PromptImportChoiceInput> = {};
        for (const item of res.items) {
          if (item.kind === "conflict") {
            initChoices[item.path] = {
              path: item.path,
              expectedEditRev: item.editRev,
              resolution: "keep_online",
              mergedBody: item.onlineBody ?? item.bundledBody ?? "",
            };
          }
        }
        setChoices(initChoices);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "预览随包资产失败。");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [client]);

  const handleConfirm = async () => {
    if (!preview || committing) return;
    setCommitting(true);
    setError("");
    try {
      const receipt = await client.commitImport({
        packageDigest: preview.packageDigest,
        choices: Object.values(choices),
        requestId: crypto.randomUUID(),
      });
      await onImported(receipt);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "随包导入提交失败。");
    } finally {
      setCommitting(false);
    }
  };

  return (
    <>
      {loading && <p className="muted">正在扫描已安装 wheel 中的随包资产并比对三向差异…</p>}
      {error && (
        <div className="ui-notice" data-tone="danger" role="alert">
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}
      {preview && (
        <div className="promptops-modal-body">
          <div className="promptops-stat-row">
            <span>总计：{preview.total}</span>
            <span>新增：{preview.counts.added ?? 0}</span>
            <span>更新：{preview.counts.updated ?? 0}</span>
            <span>已对齐：{preview.counts.aligned ?? 0}</span>
            <span>保留线上：{preview.counts.kept_online ?? 0}</span>
            <span>三路冲突：{preview.counts.conflict ?? 0}</span>
          </div>

          {preview.items.filter((i) => i.kind === "conflict").length > 0 && (
            <div className="promptops-conflict-list">
              <h4>待人工决策的三路冲突项</h4>
              {preview.items
                .filter((i) => i.kind === "conflict")
                .map((item) => {
                  const chosen = choices[item.path];
                  return (
                    <div className="promptops-subcard" key={item.path}>
                      <code>{item.path}</code>
                      <div className="promptops-radio-row">
                        {(
                          [
                            ["keep_online", "保留线上内容"],
                            ["adopt_bundled", "采纳随包新版"],
                            ["merged", "手工编辑合并稿"],
                          ] as const
                        ).map(([val, label]) => (
                          <label key={val}>
                            <input
                              type="radio"
                              name={`conflict-${item.path}`}
                              checked={chosen?.resolution === val}
                              onChange={() =>
                                setChoices({
                                  ...choices,
                                  [item.path]: {
                                    ...chosen,
                                    path: item.path,
                                    expectedEditRev: item.editRev,
                                    resolution: val,
                                  },
                                })
                              }
                            />
                            {label}
                          </label>
                        ))}
                      </div>
                      {chosen?.resolution === "merged" && (
                        <textarea
                          rows={6}
                          value={chosen.mergedBody ?? ""}
                          onChange={(e) =>
                            setChoices({
                              ...choices,
                              [item.path]: { ...chosen, mergedBody: e.target.value },
                            })
                          }
                        />
                      )}
                    </div>
                  );
                })}
            </div>
          )}

          <div className="dialog-actions">
            <button type="button" className="secondary" onClick={onClose} disabled={committing}>
              取消
            </button>
            <button type="button" onClick={handleConfirm} disabled={committing}>
              <Download size={15} />
              {committing ? "导入中…" : "确认写入草稿"}
            </button>
          </div>
        </div>
      )}
    </>
  );
}

/** 随包资产三向合并导入弹窗（仅写草稿，不直接覆盖已发布版本）。 */
export function ImportBundledModal({
  open,
  client,
  onClose,
  onImported,
}: {
  open: boolean;
  client: PromptOpsClient;
  onClose: () => void;
  onImported: (receipt: PromptReceipt) => Promise<void>;
}) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title="导入随包出厂提示词"
      description="仅将变更写入草稿区，不会自动替换当前生效版本；三路冲突项须由管理员逐项决定。"
    >
      {open && <ImportBundledBody client={client} onClose={onClose} onImported={onImported} />}
    </Modal>
  );
}

/** 发布确认弹窗内容（随 target 变更重建，确保 confirmationHash 与发布说明不跨次污染）。 */
function ReleaseDialogBody({
  target,
  title,
  client,
  onClose,
  onCommitted,
}: {
  target: PromptReleaseTarget;
  title: string;
  client: PromptOpsClient;
  onClose: () => void;
  onCommitted: (receipt: PromptReceipt) => Promise<void>;
}) {
  const [loading, setLoading] = useState(true);
  const [committing, setCommitting] = useState(false);
  const [preview, setPreview] = useState<PromptReleasePreview | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [staleConflict, setStaleConflict] = useState(false);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    void client
      .releasePreview(target)
      .then((res) => {
        if (active) {
          setPreview(res);
          setStaleConflict(false);
          setError("");
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "计算发布预览失败。");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [target, client, reloadSeq]);

  const handleCommit = async () => {
    if (!preview || !preview.canCommit || committing) return;
    setCommitting(true);
    setError("");
    try {
      const receipt = await client.commitRelease({
        target,
        confirmationHash: preview.confirmationHash,
        note: note.trim() || title,
        requestId: crypto.randomUUID(),
      });
      await onCommitted(receipt);
      onClose();
    } catch (err) {
      const isConflict =
        typeof err === "object" &&
        err !== null &&
        "status" in err &&
        (err as { status?: number }).status === 409;
      if (isConflict) {
        // 并发冲突或预览过期时立即废弃旧 confirmationHash，引导重新预览后再确认
        setPreview(null);
        setStaleConflict(true);
      }
      setError(err instanceof Error ? err.message : "发布提交失败，请重新预览后确认。");
    } finally {
      setCommitting(false);
    }
  };

  return (
    <>
      {loading && <p className="muted">正在计算发布差异与校验必需路径…</p>}
      {error && (
        <div className="ui-notice" data-tone="danger" role="alert">
          <AlertTriangle size={16} />
          <span>{error}</span>
          {staleConflict && (
            <button
              type="button"
              className="secondary compact"
              onClick={() => {
                setLoading(true);
                setError("");
                setReloadSeq((n) => n + 1);
              }}
            >
              重新预览差异
            </button>
          )}
        </div>
      )}
      {preview && (
        <div className="promptops-modal-body">
          <div className="promptops-stat-row">
            <span>动作：{preview.action}</span>
            <span>策略版本：{preview.policyVersion}</span>
            {preview.nextSnapshotLabel && <span>将生成快照：{preview.nextSnapshotLabel}</span>}
            {preview.convertedFromLegacy && <span>将自动转换旧格式快照到当前结构</span>}
          </div>

          {preview.issues.length > 0 && (
            <div className="ui-notice" data-tone="danger" role="alert">
              <AlertTriangle size={16} />
              <ul>
                {preview.issues.map((issue, idx) => (
                  <li key={idx}>
                    <code>{issue.path || "global"}</code>: [{issue.code}] {issue.message}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {preview.noChange ? (
            <p className="ui-notice" data-tone="info">
              <CheckCircle2 size={16} />
              本次内容与当前生效版本完全一致，提交将仅清理无差异草稿，不生成新版本。
            </p>
          ) : (
            <div className="promptops-subcard">
              <h4>变更清单（{preview.changes.length} 项）</h4>
              <ul className="promptops-change-list">
                {preview.changes.slice(0, 40).map((item, idx) => (
                  <li key={idx}>
                    <code>{String(item.path ?? "")}</code>：
                    {item.fromVersion ? `v${String(item.fromVersion)}` : "新建"} →{" "}
                    {item.toVersion ? `v${String(item.toVersion)}` : "退出生效"}
                  </li>
                ))}
                {preview.changes.length > 40 && (
                  <li className="muted">其余 {preview.changes.length - 40} 项省略…</li>
                )}
              </ul>
            </div>
          )}

          <label className="field">
            <span>发布说明（将写入不可变版本与快照记录）</span>
            <input
              type="text"
              maxLength={500}
              placeholder="例如：更新财务周报核对提示，突出零实付日期跟进建议"
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>

          <div className="dialog-actions">
            <button type="button" className="secondary" onClick={onClose} disabled={committing}>
              取消
            </button>
            <button
              type="button"
              disabled={!preview.canCommit || committing}
              onClick={handleCommit}
            >
              <Send size={15} />
              {committing ? "提交中…" : "确认发布"}
            </button>
          </div>
        </div>
      )}
    </>
  );
}

/** 单文件发布、整体发布（S001/S002）与整库快照恢复确认弹窗。 */
export function ReleaseDialog({
  open,
  target,
  client,
  onClose,
  onCommitted,
}: {
  open: boolean;
  target: PromptReleaseTarget | null;
  client: PromptOpsClient;
  onClose: () => void;
  onCommitted: (receipt: PromptReceipt) => Promise<void>;
}) {
  const title =
    target?.kind === "file"
      ? `单独发布文件 · ${target.path}`
      : target?.kind === "restore"
        ? `恢复整库快照 · S${String(target.snapshotNo ?? 0).padStart(3, "0")}`
        : "整体发布全库提示词";

  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title={title}
      description="所有新受理的任务将在提交后立即采用新代次；在途任务继续保留原受理绑定。"
    >
      {open && target && (
        <ReleaseDialogBody
          key={`${target.kind}:${target.path ?? ""}:${target.snapshotNo ?? ""}`}
          target={target}
          title={title}
          client={client}
          onClose={onClose}
          onCommitted={onCommitted}
        />
      )}
    </Modal>
  );
}
