"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Download,
  FilePlus2,
  FolderTree,
  RefreshCw,
  Search,
  Send,
} from "lucide-react";
import type { PagePayload } from "@/contracts/page";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { Modal } from "@/components/ui/dialog";
import {
  createPromptOpsClient,
  type PromptFileDetail,
  type PromptReleaseTarget,
  type PromptTree,
  type PromptTreeItem,
} from "./client";
import { PromptEditor } from "./editor";
import { PromptHistoryPanel } from "./history";
import { ImportBundledModal, ReleaseDialog } from "./release";

/** 平台管理员专用 PromptOps 资产库控制台（/platform/promptops）。 */
export function PromptOpsPage({ payload }: { payload: PagePayload }) {
  const api = useDocumentSession();
  const client = useMemo(() => createPromptOpsClient(api), [api]);

  const [tree, setTree] = useState<PromptTree | null>(null);
  const [search, setSearch] = useState("");
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [detail, setDetail] = useState<PromptFileDetail | null>(null);
  const [loadingTree, setLoadingTree] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [error, setError] = useState("");
  const [dirty, setDirty] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [mobilePane, setMobilePane] = useState<"tree" | "editor">("tree");

  const [importOpen, setImportOpen] = useState(false);
  const [releaseTarget, setReleaseTarget] = useState<PromptReleaseTarget | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [newPath, setNewPath] = useState("tasks/custom/guide.md");
  const [newBody, setNewBody] = useState("# 新建提示词\n\n请填写受管指令正文。\n");
  const [creating, setCreating] = useState(false);

  const loadTree = useCallback(
    async (q = search) => {
      setLoadingTree(true);
      setError("");
      try {
        const res = await client.tree({ q: q.trim() || undefined, limit: 200 });
        setTree(res);
      } catch (err) {
        setError(err instanceof Error ? err.message : "加载提示词文件树失败。");
      } finally {
        setLoadingTree(false);
      }
    },
    [client, search],
  );

  const loadFile = useCallback(
    async (path: string, version?: number) => {
      setLoadingFile(true);
      setError("");
      try {
        const res = await client.file(path, version);
        setSelectedPath(path);
        setDetail(res);
        setMobilePane("editor");
      } catch (err) {
        setError(err instanceof Error ? err.message : "读取提示词文件详情失败。");
      } finally {
        setLoadingFile(false);
      }
    },
    [client],
  );

  useEffect(() => {
    let active = true;
    void client
      .tree({ limit: 200 })
      .then((res) => {
        if (active) {
          setTree(res);
          setError("");
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "加载提示词文件树失败。");
      });
    const clear = api.onClear(() => {
      setTree(null);
      setDetail(null);
      setSelectedPath(null);
    });
    return () => {
      active = false;
      clear();
    };
  }, [api, client]);

  useEffect(() => {
    api.setDirty(dirty);
    return () => api.setDirty(false);
  }, [api, dirty]);

  // 按顶层目录分组展示文件树
  const groupedItems = useMemo(() => {
    const groups = new Map<string, PromptTreeItem[]>();
    for (const item of tree?.items ?? []) {
      const top = item.path.includes("/") ? item.path.split("/", 1)[0] : "root";
      const list = groups.get(top) ?? [];
      list.push(item);
      groups.set(top, list);
    }
    return [...groups.entries()];
  }, [tree]);

  const handleSelectFile = (path: string) => {
    if (
      dirty &&
      !window.confirm("当前文件存在未保存的本地编辑，切换将丢弃未保存修改，确定继续？")
    ) {
      return;
    }
    void loadFile(path);
  };

  const handleCreateFile = async () => {
    if (creating) return;
    setCreating(true);
    setError("");
    try {
      await client.saveDraft({
        path: newPath.trim(),
        body: newBody,
        expectedEditRev: 0,
        baseEpoch: 0,
        requestId: crypto.randomUUID(),
      });
      setCreateOpen(false);
      await loadTree();
      await loadFile(newPath.trim());
    } catch (err) {
      setError(err instanceof Error ? err.message : "新建提示词失败。");
    } finally {
      setCreating(false);
    }
  };

  if (!payload.session.isPlatformAdmin) {
    return (
      <section className="ui-panel">
        <p className="ui-notice" data-tone="warning">
          <AlertTriangle size={16} /> 仅平台管理员可管理提示词资产。
        </p>
      </section>
    );
  }

  return (
    <section className="promptops-page" aria-label="提示词管理">
      <header className="promptops-header">
        <div>
          <p className="eyebrow">PROMPTOPS · VERSIONED ASSETS</p>
          <h2>提示词资产库与在线发布</h2>
          <p className="muted">
            {tree?.hasBaseline
              ? `当前生效代次 G${tree.headGeneration} · 最近整库快照 ${tree.latestSnapshotLabel ?? "无"} · 未发布草稿 ${tree.draftCount} 项`
              : "尚未建立首个生效基线：请先“导入随包提示词”，再执行“整体发布”建立 S001。"}
          </p>
        </div>
        <div className="promptops-actions">
          <button type="button" className="secondary" onClick={() => setImportOpen(true)}>
            <Download size={15} />
            导入随包提示词
          </button>
          <button type="button" className="secondary" onClick={() => setCreateOpen(true)}>
            <FilePlus2 size={15} />
            新建文件
          </button>
          <button
            type="button"
            disabled={dirty}
            title={dirty ? "请先保存当前编辑中的草稿" : "整体发布全部已保存草稿并生成整库快照"}
            onClick={() => setReleaseTarget({ kind: "all", path: null, snapshotNo: null })}
          >
            <Send size={15} />
            整体发布
          </button>
        </div>
      </header>

      {error && (
        <div className="ui-notice" data-tone="danger" role="alert">
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}

      {/* 390px 窄屏下切换文件树与编辑区 */}
      <div className="promptops-mobile-switch">
        <button
          type="button"
          className={mobilePane === "tree" ? "tab active" : "tab"}
          onClick={() => setMobilePane("tree")}
        >
          <FolderTree size={14} />
          文件树（{tree?.total ?? 0}）
        </button>
        <button
          type="button"
          className={mobilePane === "editor" ? "tab active" : "tab"}
          onClick={() => setMobilePane("editor")}
        >
          编辑与历史
        </button>
      </div>

      <div className="promptops-grid" data-mobile-pane={mobilePane}>
        <aside className="promptops-tree-panel" aria-label="提示词文件树">
          <form
            className="promptops-search"
            onSubmit={(e) => {
              e.preventDefault();
              void loadTree(search);
            }}
          >
            <Search size={15} aria-hidden="true" />
            <input
              type="search"
              placeholder="搜索完整路径或标题…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <button type="submit" className="icon-button" aria-label="刷新文件树">
              <RefreshCw size={14} />
            </button>
          </form>

          {loadingTree ? (
            <p className="muted">正在加载文件树…</p>
          ) : groupedItems.length === 0 ? (
            <p className="muted">当前暂无提示词资产，请点击右上角“导入随包提示词”。</p>
          ) : (
            <div className="promptops-tree-groups">
              {groupedItems.map(([group, items]) => (
                <div className="promptops-tree-group" key={group}>
                  <h3 className="promptops-group-title">{group}/</h3>
                  <ul>
                    {items.map((item) => (
                      <li key={item.path}>
                        <button
                          type="button"
                          className={
                            selectedPath === item.path
                              ? "promptops-tree-item active"
                              : "promptops-tree-item"
                          }
                          onClick={() => handleSelectFile(item.path)}
                        >
                          <span className="promptops-tree-path">{item.path}</span>
                          <span className="promptops-tree-meta">
                            <span>{item.activeVersion ? `v${item.activeVersion}` : "未发"}</span>
                            {item.draftStatus !== "none" && (
                              <span className="promptops-dot" title="存在未发布草稿">
                                草稿
                              </span>
                            )}
                            {item.usageStatus === "unwired" && (
                              <span className="muted">未接入</span>
                            )}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </aside>

        <div className="promptops-workspace">
          {loadingFile ? (
            <div className="ui-panel">
              <p className="muted">正在加载文件内容…</p>
            </div>
          ) : detail ? (
            <>
              <PromptEditor
                key={`${detail.path}:${detail.viewingVersion ?? detail.activeVersion ?? 0}:${detail.editRev}:${String(detail.readonly)}`}
                client={client}
                detail={detail}
                hasBaseline={Boolean(tree?.hasBaseline)}
                onSaved={async (path) => {
                  await loadTree();
                  await loadFile(path);
                  setRefreshKey((k) => k + 1);
                }}
                onRequestSingleRelease={(path) =>
                  setReleaseTarget({ kind: "file", path, snapshotNo: null })
                }
                onDirtyChange={setDirty}
                onReturnToLatest={() => {
                  if (selectedPath) void loadFile(selectedPath);
                }}
              />
              <PromptHistoryPanel
                client={client}
                selectedPath={selectedPath}
                currentEditRev={detail.editRev}
                currentActiveEpoch={detail.activeEpoch}
                refreshKey={refreshKey}
                onInspectVersion={(path, version) => {
                  if (
                    dirty &&
                    !window.confirm(
                      "当前文件存在未保存的本地编辑，查看历史版本将丢弃未保存修改，确定继续？",
                    )
                  ) {
                    return;
                  }
                  void loadFile(path, version);
                }}
                onRestoredToDraft={async (path) => {
                  await loadTree();
                  await loadFile(path);
                  setRefreshKey((k) => k + 1);
                }}
                onRequestSnapshotRestore={(snapshotNo) =>
                  setReleaseTarget({ kind: "restore", path: null, snapshotNo })
                }
              />
            </>
          ) : (
            <div className="ui-panel promptops-empty">
              <p className="muted">从左侧选择任意提示词文件进行编辑、变量试填预览或单独发布。</p>
            </div>
          )}
        </div>
      </div>

      <ImportBundledModal
        open={importOpen}
        client={client}
        onClose={() => setImportOpen(false)}
        onImported={async () => {
          await loadTree();
          if (selectedPath) await loadFile(selectedPath);
          setRefreshKey((k) => k + 1);
        }}
      />

      <ReleaseDialog
        open={releaseTarget !== null}
        target={releaseTarget}
        client={client}
        onClose={() => setReleaseTarget(null)}
        onCommitted={async () => {
          await loadTree();
          if (selectedPath) await loadFile(selectedPath);
          setRefreshKey((k) => k + 1);
        }}
      />

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="新建在线提示词文件"
        description="使用规范相对 POSIX 路径（.md 或 .json）；新建后保存在草稿区，未接入策略的文件可独立发布。"
      >
        <div className="promptops-modal-body">
          <label className="field">
            <span>规范路径</span>
            <input
              type="text"
              value={newPath}
              onChange={(e) => setNewPath(e.target.value)}
              placeholder="例如：tasks/business_report/scenes/custom/summary.md"
            />
          </label>
          <label className="field">
            <span>初始正文</span>
            <textarea rows={8} value={newBody} onChange={(e) => setNewBody(e.target.value)} />
          </label>
          <div className="dialog-actions">
            <button type="button" className="secondary" onClick={() => setCreateOpen(false)}>
              取消
            </button>
            <button type="button" disabled={creating} onClick={() => void handleCreateFile()}>
              {creating ? "创建中…" : "保存为草稿"}
            </button>
          </div>
        </div>
      </Modal>
    </section>
  );
}
