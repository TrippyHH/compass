"use client";
import { useEffect, useState } from "react";
import { Eye, History, RotateCcw } from "lucide-react";
import type { PromptHistory, PromptOpsClient, PromptSnapshot, PromptSnapshots } from "./client";

/** 文件不可变历史版本与整库快照（S001/S002/...）回看、还原草稿与整库恢复面板。 */
export function PromptHistoryPanel({
  client,
  selectedPath,
  currentEditRev,
  currentActiveEpoch,
  refreshKey,
  onInspectVersion,
  onRestoredToDraft,
  onRequestSnapshotRestore,
}: {
  client: PromptOpsClient;
  selectedPath: string | null;
  currentEditRev: number;
  currentActiveEpoch: number;
  refreshKey: number;
  onInspectVersion: (path: string, version: number) => void;
  onRestoredToDraft: (path: string) => Promise<void>;
  onRequestSnapshotRestore: (snapshotNo: number) => void;
}) {
  const [mode, setMode] = useState<"file" | "snapshots">("file");
  const [fileHistory, setFileHistory] = useState<PromptHistory | null>(null);
  const [snapshots, setSnapshots] = useState<PromptSnapshots | null>(null);
  const [expandedSnap, setExpandedSnap] = useState<PromptSnapshot | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    if (mode === "file" && selectedPath) {
      void client
        .history(selectedPath)
        .then((res) => {
          if (active) {
            setError("");
            setFileHistory(res);
          }
        })
        .catch(() => {
          if (active) setError("加载文件历史失败。");
        });
    } else if (mode === "snapshots") {
      void client
        .snapshots()
        .then((res) => {
          if (active) {
            setError("");
            setSnapshots(res);
          }
        })
        .catch(() => {
          if (active) setError("加载整库快照失败。");
        });
    }
    return () => {
      active = false;
    };
  }, [client, mode, selectedPath, refreshKey]);

  const handleDraftFromVersion = async (version: number) => {
    if (!selectedPath || busy) return;
    setBusy(true);
    setError("");
    try {
      await client.draftFromVersion({
        path: selectedPath,
        version,
        expectedEditRev: currentEditRev,
        baseEpoch: currentActiveEpoch,
        requestId: crypto.randomUUID(),
      });
      await onRestoredToDraft(selectedPath);
    } catch (err) {
      setError(err instanceof Error ? err.message : "还原到草稿失败。");
    } finally {
      setBusy(false);
    }
  };

  const handleInspectSnapshot = async (snapshotNo: number) => {
    setBusy(true);
    try {
      const detail = await client.snapshot(snapshotNo);
      setExpandedSnap(detail);
    } catch {
      setError("加载快照清单失败。");
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="promptops-history" aria-label="版本历史与整库快照">
      <div className="promptops-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "file"}
          className={mode === "file" ? "tab active" : "tab"}
          onClick={() => setMode("file")}
        >
          <History size={14} />
          文件历史
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "snapshots"}
          className={mode === "snapshots" ? "tab active" : "tab"}
          onClick={() => setMode("snapshots")}
        >
          整库快照
        </button>
      </div>

      {error && (
        <p className="ui-notice" data-tone="danger">
          {error}
        </p>
      )}

      {mode === "file" && (
        <div className="promptops-history-list">
          {!selectedPath ? (
            <p className="muted">请先从左侧选择提示词文件。</p>
          ) : !fileHistory || fileHistory.items.length === 0 ? (
            <p className="muted">此文件尚无已发布历史版本。</p>
          ) : (
            fileHistory.items.map((item) => (
              <div className="promptops-history-item" key={item.version}>
                <div className="promptops-path-row">
                  <strong>v{item.version}</strong>
                  {item.isActive && <span className="status">当前生效</span>}
                  <span className="muted">{item.sha256.slice(0, 8)}</span>
                </div>
                <p className="muted">{item.note || "无说明"}</p>
                <div className="promptops-item-actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => onInspectVersion(item.path, item.version)}
                  >
                    <Eye size={13} />
                    查看正文
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void handleDraftFromVersion(item.version)}
                  >
                    <RotateCcw size={13} />
                    还原到草稿
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {mode === "snapshots" && (
        <div className="promptops-history-list">
          {!snapshots || snapshots.items.length === 0 ? (
            <p className="muted">尚未生成整库快照（请先导入并整体发布 S001）。</p>
          ) : (
            snapshots.items.map((snap) => (
              <div className="promptops-history-item" key={snap.snapshotNo}>
                <div className="promptops-path-row">
                  <strong>{snap.label ?? `S${snap.snapshotNo}`}</strong>
                  <span className="status status-muted">G{snap.generation}</span>
                  {snap.isCurrent && <span className="status">当前</span>}
                  {snap.isLegacyLayout && <span className="status status-muted">旧格式</span>}
                </div>
                <p className="muted">
                  {snap.fileCount} 项资产 · {snap.policyVersion} · {snap.note || "整库发布"}
                </p>
                <div className="promptops-item-actions">
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void handleInspectSnapshot(snap.snapshotNo)}
                  >
                    <Eye size={13} />
                    查看清单
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => onRequestSnapshotRestore(snap.snapshotNo)}
                  >
                    <RotateCcw size={13} />
                    恢复此快照
                  </button>
                </div>
              </div>
            ))
          )}

          {expandedSnap && (
            <div className="promptops-subcard">
              <div className="promptops-subcard-head">
                <h4>
                  快照清单 · {expandedSnap.label}（共 {expandedSnap.total} 项）
                </h4>
                <button type="button" className="secondary" onClick={() => setExpandedSnap(null)}>
                  收起
                </button>
              </div>
              <ul className="promptops-change-list">
                {expandedSnap.items.map((entry) => (
                  <li key={entry.path}>
                    <button
                      type="button"
                      className="link-button"
                      onClick={() => onInspectVersion(entry.path, entry.version)}
                    >
                      <code>{entry.path}</code> @ v{entry.version}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
