"use client";
import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Eye,
  FileCode2,
  Play,
  Plus,
  RotateCcw,
  Save,
  Send,
  Trash2,
} from "lucide-react";
import { AnalysisMarkdown } from "@/components/analysis-markdown";
import type { PromptFileDetail, PromptOpsClient, PromptRendered } from "./client";

type ToolExample = { description: string; argumentsText: string };
type ToolAssetParsed = {
  name: string;
  description: string;
  parameters: Record<string, unknown>;
  examples: { description: string; arguments: Record<string, unknown> }[];
};

type SceneItem = {
  scene_id: string;
  category_id: string;
  category_name: string;
  name: string;
  description: string;
  task_type: string;
  difficulty: string;
  response_mode: string;
  required_capabilities: string[];
  examples?: string[];
};

function parseInitialToolState(detail: PromptFileDetail): {
  desc: string;
  paramDescs: Record<string, string>;
  examples: ToolExample[];
} {
  if (detail.assetKind !== "tool_json") {
    return { desc: "", paramDescs: {}, examples: [] };
  }
  try {
    const parsed = JSON.parse(detail.body) as ToolAssetParsed;
    const props = (parsed.parameters?.properties ?? {}) as Record<string, Record<string, unknown>>;
    const paramDescs: Record<string, string> = {};
    for (const [k, v] of Object.entries(props)) {
      if (v && typeof v === "object") {
        paramDescs[k] = typeof v.description === "string" ? v.description : "";
      }
    }
    return {
      desc: parsed.description ?? "",
      paramDescs,
      examples: (parsed.examples ?? []).map((item) => ({
        description: item.description ?? "",
        argumentsText: JSON.stringify(item.arguments ?? {}, null, 2),
      })),
    };
  } catch {
    return { desc: "", paramDescs: {}, examples: [] };
  }
}

function buildInitialVarValues(detail: PromptFileDetail): Record<string, string> {
  const defaults: Record<string, string> = {};
  for (const v of detail.variables) {
    defaults[v.name] = v.sample || v.default || "";
  }
  return defaults;
}

/** 提示词与结构化 JSON 资产编辑器（Markdown 预览 + 工具只读 Schema 表单 + 变量试填）。 */
export function PromptEditor({
  client,
  detail,
  hasBaseline,
  onSaved,
  onRequestSingleRelease,
  onDirtyChange,
  onReturnToLatest,
}: {
  client: PromptOpsClient;
  detail: PromptFileDetail;
  hasBaseline: boolean;
  onSaved: (path: string) => Promise<void>;
  onRequestSingleRelease: (path: string) => void;
  onDirtyChange: (dirty: boolean) => void;
  onReturnToLatest: () => void;
}) {
  const initialTool = parseInitialToolState(detail);
  const [body, setBody] = useState(detail.body);
  const [tab, setTab] = useState<"edit" | "preview" | "render" | "usages">("edit");
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [varValues, setVarValues] = useState<Record<string, string>>(() =>
    buildInitialVarValues(detail),
  );
  const [renderResult, setRenderResult] = useState<PromptRendered | null>(null);
  const [rendering, setRendering] = useState(false);

  // 工具结构化编辑表单状态（Schema 严格只读，仅开放描述、参数注释与调用示例）
  const [toolDesc, setToolDesc] = useState(initialTool.desc);
  const [toolParamDescs, setToolParamDescs] = useState<Record<string, string>>(
    initialTool.paramDescs,
  );
  const [toolExamples, setToolExamples] = useState<ToolExample[]>(initialTool.examples);
  const [toolJsonInvalid, setToolJsonInvalid] = useState(false);
  const [sceneSearch, setSceneSearch] = useState("");

  const dirty = !detail.readonly && body !== detail.body;

  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);

  // 根据工具结构化表单状态回写标准化 JSON 正文（保持参数 Schema 结构原封不动）
  const syncToolBody = (
    nextDesc: string,
    nextParamDescs: Record<string, string>,
    nextExamples: ToolExample[],
  ) => {
    try {
      const parsed = JSON.parse(detail.body) as ToolAssetParsed;
      const cloned = structuredClone(parsed);
      cloned.description = nextDesc;
      const props = (cloned.parameters?.properties ?? {}) as Record<
        string,
        Record<string, unknown>
      >;
      for (const [k, desc] of Object.entries(nextParamDescs)) {
        if (props[k] && typeof props[k] === "object") {
          if (desc.trim()) props[k].description = desc;
          else delete props[k].description;
        }
      }
      cloned.examples = nextExamples.map((ex) => ({
        description: ex.description,
        arguments: JSON.parse(ex.argumentsText || "{}") as Record<string, unknown>,
      }));
      setBody(`${JSON.stringify(cloned, null, 2)}\n`);
      setToolJsonInvalid(false);
      setErrorMsg("");
    } catch {
      setToolJsonInvalid(true);
      setErrorMsg("调用示例中的 arguments 必须是合法 JSON 对象，请修正后再保存。");
    }
  };

  // 解析 40 场景聚合 JSON 以便只开放名称/描述/示例编辑，锁定固定路由属性
  const parsedScenes = useMemo<{ version: string; scenes: SceneItem[] } | null>(() => {
    if (detail.assetKind !== "scenes_json") return null;
    try {
      return JSON.parse(body) as { version: string; scenes: SceneItem[] };
    } catch {
      return null;
    }
  }, [body, detail.assetKind]);

  const updateSceneField = (
    sceneId: string,
    field: "name" | "description" | "examples",
    value: string | string[],
  ) => {
    if (!parsedScenes) return;
    const next = {
      ...parsedScenes,
      scenes: parsedScenes.scenes.map((s) =>
        s.scene_id === sceneId ? { ...s, [field]: value } : s,
      ),
    };
    setBody(`${JSON.stringify(next, null, 2)}\n`);
  };

  const handleSave = async () => {
    if (saving || detail.readonly) return;
    setSaving(true);
    setErrorMsg("");
    setStatusMsg("");
    try {
      const receipt = await client.saveDraft({
        path: detail.path,
        body,
        expectedEditRev: detail.editRev,
        baseEpoch: detail.activeEpoch,
        requestId: crypto.randomUUID(),
      });
      const warnCount = receipt.issues?.length ?? 0;
      setStatusMsg(
        warnCount > 0
          ? `草稿已保存（rev ${receipt.editRev}），存在 ${warnCount} 项发布前待修正提醒。`
          : `草稿已保存（rev ${receipt.editRev}）。`,
      );
      await onSaved(detail.path);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "保存草稿失败，请重试。";
      setErrorMsg(msg);
    } finally {
      setSaving(false);
    }
  };

  const handleRenderPreview = async () => {
    setRendering(true);
    setErrorMsg("");
    try {
      const res = await client.renderPreview({
        path: detail.path,
        body,
        variables: varValues,
      });
      setRenderResult(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "预览渲染失败。");
    } finally {
      setRendering(false);
    }
  };

  const handleDownload = () => {
    const blob = new Blob([body], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = detail.path.split("/").pop() || "prompt.md";
    a.click();
    URL.revokeObjectURL(url);
  };

  const draftBadge =
    detail.draftStatus === "stale"
      ? "基线已变 · 需核对"
      : detail.draftStatus === "new"
        ? "新草稿"
        : detail.draftStatus === "draft"
          ? "有未发布草稿"
          : "已与生效版同步";

  return (
    <div className="promptops-editor">
      <div className="promptops-editor-head">
        <div>
          <div className="promptops-path-row">
            <code className="promptops-path">{detail.path}</code>
            <span className="status status-muted">
              {detail.activeVersion ? `生效 v${detail.activeVersion}` : "尚未生效"}
            </span>
            <span
              className="status"
              data-tone={detail.draftStatus === "stale" ? "warning" : "info"}
            >
              {detail.readonly && detail.viewingVersion
                ? `只读历史 v${detail.viewingVersion}`
                : draftBadge}
            </span>
            <span className="status status-muted">
              {detail.usageStatus === "active"
                ? `已接入（${detail.usages.length} 处）`
                : "尚未接入"}
            </span>
          </div>
          <p className="muted promptops-subtitle">
            {detail.title} · 修订 rev {detail.editRev} · 生效代次 epoch {detail.activeEpoch}
          </p>
        </div>

        <div className="promptops-actions">
          {detail.readonly ? (
            <button type="button" className="secondary" onClick={onReturnToLatest}>
              <RotateCcw size={15} />
              返回当前工作区
            </button>
          ) : (
            <>
              <button
                type="button"
                className="secondary"
                onClick={handleDownload}
                title="下载当前文件正文"
              >
                <Download size={15} />
                下载
              </button>
              <button
                type="button"
                className="secondary"
                disabled={saving || toolJsonInvalid || (!dirty && detail.draftStatus !== "stale")}
                onClick={handleSave}
              >
                <Save size={15} />
                {saving
                  ? "保存中…"
                  : detail.draftStatus === "stale" && !dirty
                    ? "刷新草稿基线"
                    : "保存草稿"}
              </button>
              <button
                type="button"
                disabled={saving || dirty || !hasBaseline || detail.draftStatus === "none"}
                title={
                  !hasBaseline
                    ? "请先执行首次整体发布 S001"
                    : dirty
                      ? "请先保存本地修改"
                      : "单独发布此文件"
                }
                onClick={() => onRequestSingleRelease(detail.path)}
              >
                <Send size={15} />
                发布此文件
              </button>
            </>
          )}
        </div>
      </div>

      {detail.draftStatus === "stale" && !detail.readonly && (
        <div className="ui-notice" data-tone="warning" role="alert">
          <AlertTriangle size={16} />
          <span>
            此文件的生效版本已发生变更（草稿原基线 epoch {detail.draftBaseEpoch ?? 0}，当前 epoch{" "}
            {detail.activeEpoch}）。请核对正文后重新点击“保存草稿”刷新基线，再执行发布。
          </span>
        </div>
      )}

      {errorMsg && (
        <div className="ui-notice" data-tone="danger" role="alert">
          <AlertTriangle size={16} />
          <span>{errorMsg}</span>
        </div>
      )}

      {statusMsg && (
        <div className="ui-notice" data-tone="success" role="status">
          <CheckCircle2 size={16} />
          <span>{statusMsg}</span>
        </div>
      )}

      <div className="promptops-tabs" role="tablist" aria-label="编辑与预览切换">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "edit"}
          className={tab === "edit" ? "tab active" : "tab"}
          onClick={() => setTab("edit")}
        >
          <FileCode2 size={14} />
          {detail.assetKind === "tool_json"
            ? "工具声明编辑"
            : detail.assetKind === "scenes_json"
              ? "40 场景目录"
              : "正文编辑"}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "preview"}
          className={tab === "preview" ? "tab active" : "tab"}
          onClick={() => setTab("preview")}
        >
          <Eye size={14} />
          {detail.assetKind === "markdown" ? "安全渲染预览" : "完整 JSON 预览"}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "render"}
          className={tab === "render" ? "tab active" : "tab"}
          onClick={() => {
            setTab("render");
            void handleRenderPreview();
          }}
        >
          <Play size={14} />
          变量试填与校验
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "usages"}
          className={tab === "usages" ? "tab active" : "tab"}
          onClick={() => setTab("usages")}
        >
          使用位置（{detail.usages.length}）
        </button>
      </div>

      {tab === "edit" && detail.assetKind === "tool_json" && (
        <div className="promptops-tool-editor">
          <label className="field">
            <span>工具说明（description，与示例合计上限 2000 字符）</span>
            <textarea
              rows={4}
              value={toolDesc}
              disabled={detail.readonly}
              onChange={(e) => {
                setToolDesc(e.target.value);
                syncToolBody(e.target.value, toolParamDescs, toolExamples);
              }}
            />
          </label>

          {Object.keys(toolParamDescs).length > 0 && (
            <div className="promptops-subcard">
              <h4>参数说明注释（仅可编辑 description，参数名/类型/必填由代码维护）</h4>
              {Object.entries(toolParamDescs).map(([paramName, desc]) => (
                <label className="field" key={paramName}>
                  <span>
                    <code>{paramName}</code>
                  </span>
                  <input
                    type="text"
                    value={desc}
                    disabled={detail.readonly}
                    placeholder="补充该参数的自然语言使用说明"
                    onChange={(e) => {
                      const next = { ...toolParamDescs, [paramName]: e.target.value };
                      setToolParamDescs(next);
                      syncToolBody(toolDesc, next, toolExamples);
                    }}
                  />
                </label>
              ))}
            </div>
          )}

          <div className="promptops-subcard">
            <div className="promptops-subcard-head">
              <h4>调用示例（arguments 须符合代码 JSON Schema）</h4>
              {!detail.readonly && (
                <button
                  type="button"
                  className="secondary"
                  onClick={() => {
                    const next = [...toolExamples, { description: "", argumentsText: "{}" }];
                    setToolExamples(next);
                  }}
                >
                  <Plus size={14} />
                  添加示例
                </button>
              )}
            </div>
            {toolExamples.length === 0 && <p className="muted">暂无调用示例。</p>}
            {toolExamples.map((ex, idx) => (
              <div className="promptops-example-row" key={idx}>
                <div className="promptops-example-fields">
                  <input
                    type="text"
                    placeholder="示例说明（例如：查询可用连接）"
                    value={ex.description}
                    disabled={detail.readonly}
                    onChange={(e) => {
                      const next = toolExamples.map((item, i) =>
                        i === idx ? { ...item, description: e.target.value } : item,
                      );
                      setToolExamples(next);
                      syncToolBody(toolDesc, toolParamDescs, next);
                    }}
                  />
                  <textarea
                    rows={3}
                    className="code-input"
                    value={ex.argumentsText}
                    disabled={detail.readonly}
                    onChange={(e) => {
                      const next = toolExamples.map((item, i) =>
                        i === idx ? { ...item, argumentsText: e.target.value } : item,
                      );
                      setToolExamples(next);
                      syncToolBody(toolDesc, toolParamDescs, next);
                    }}
                  />
                </div>
                {!detail.readonly && (
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="删除示例"
                    onClick={() => {
                      const next = toolExamples.filter((_, i) => i !== idx);
                      setToolExamples(next);
                      syncToolBody(toolDesc, toolParamDescs, next);
                    }}
                  >
                    <Trash2 size={15} />
                  </button>
                )}
              </div>
            ))}
          </div>

          <div className="promptops-subcard">
            <h4>代码权威参数 Schema（只读，随工程代码发布）</h4>
            <pre className="promptops-code-readonly" tabIndex={0}>
              {JSON.stringify(detail.codeSchema?.parameters ?? {}, null, 2)}
            </pre>
          </div>
        </div>
      )}

      {tab === "edit" && detail.assetKind === "scenes_json" && parsedScenes && (
        <div className="promptops-scenes-editor">
          <div className="promptops-scenes-bar">
            <input
              type="search"
              placeholder="筛选场景 ID、名称或描述…"
              value={sceneSearch}
              onChange={(e) => setSceneSearch(e.target.value)}
            />
            <span className="muted">共 {parsedScenes.scenes.length} 个场景（路由字段只读）</span>
          </div>
          <div className="promptops-scenes-list">
            {parsedScenes.scenes
              .filter((s) => {
                const needle = sceneSearch.trim().toLowerCase();
                if (!needle) return true;
                return (
                  s.scene_id.toLowerCase().includes(needle) ||
                  s.name.toLowerCase().includes(needle) ||
                  s.description.toLowerCase().includes(needle)
                );
              })
              .map((scene) => (
                <div className="promptops-subcard" key={scene.scene_id}>
                  <div className="promptops-path-row">
                    <code>{scene.scene_id}</code>
                    <span className="status status-muted">{scene.category_name}</span>
                    <span className="status status-muted">{scene.task_type}</span>
                    <span className="status status-muted">{scene.difficulty}</span>
                    <span className="status status-muted">{scene.response_mode}</span>
                  </div>
                  <label className="field">
                    <span>场景名称</span>
                    <input
                      type="text"
                      value={scene.name}
                      disabled={detail.readonly}
                      onChange={(e) => updateSceneField(scene.scene_id, "name", e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>分类描述（参与实际意图识别）</span>
                    <textarea
                      rows={2}
                      value={scene.description}
                      disabled={detail.readonly}
                      onChange={(e) =>
                        updateSceneField(scene.scene_id, "description", e.target.value)
                      }
                    />
                  </label>
                  <label className="field">
                    <span>识别示例（每行一条）</span>
                    <textarea
                      rows={2}
                      value={(scene.examples ?? []).join("\n")}
                      disabled={detail.readonly}
                      onChange={(e) =>
                        updateSceneField(
                          scene.scene_id,
                          "examples",
                          e.target.value
                            .split("\n")
                            .map((x) => x.trim())
                            .filter(Boolean),
                        )
                      }
                    />
                  </label>
                </div>
              ))}
          </div>
        </div>
      )}

      {tab === "edit" &&
        detail.assetKind !== "tool_json" &&
        !(detail.assetKind === "scenes_json" && parsedScenes) && (
          <div className="promptops-raw-editor">
            <textarea
              className="promptops-textarea"
              aria-label="提示词正文"
              rows={20}
              value={body}
              readOnly={detail.readonly}
              onChange={(e) => setBody(e.target.value)}
            />
          </div>
        )}

      {tab === "preview" && (
        <div className="promptops-preview-box">
          {detail.assetKind === "markdown" ? (
            <AnalysisMarkdown source={body} embedded />
          ) : (
            <pre className="promptops-code-readonly" tabIndex={0}>
              {body}
            </pre>
          )}
        </div>
      )}

      {tab === "render" && (
        <div className="promptops-render-panel">
          <div className="promptops-var-grid">
            {detail.variables.length === 0 ? (
              <p className="muted">
                此文件当前未声明模板变量，点击下方按钮执行语法与 Schema 校验。
              </p>
            ) : (
              detail.variables.map((v) => (
                <label className="field" key={v.name}>
                  <span>
                    <code>{`{{${v.name}}}`}</code> · {v.description}
                  </span>
                  <input
                    type="text"
                    value={varValues[v.name] ?? ""}
                    onChange={(e) => setVarValues({ ...varValues, [v.name]: e.target.value })}
                  />
                </label>
              ))
            )}
          </div>
          <button
            type="button"
            className="secondary"
            disabled={rendering}
            onClick={handleRenderPreview}
          >
            <Play size={14} />
            {rendering ? "校验并渲染中…" : "重新试填预览"}
          </button>

          {renderResult && (
            <div className="promptops-render-result">
              {renderResult.issues.length > 0 ? (
                <div className="ui-notice" data-tone="danger">
                  <AlertTriangle size={16} />
                  <ul>
                    {renderResult.issues.map((issue, idx) => (
                      <li key={idx}>
                        [{issue.code}] {issue.message}
                        {issue.line ? `（第 ${issue.line} 行）` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : (
                <>
                  <p className="ui-notice" data-tone="success">
                    <CheckCircle2 size={16} />
                    模板语法与资产结构校验全部通过。
                  </p>
                  <pre className="promptops-code-readonly" tabIndex={0}>
                    {renderResult.rendered ?? ""}
                  </pre>
                </>
              )}
            </div>
          )}
        </div>
      )}

      {tab === "usages" && (
        <div className="promptops-usages">
          {detail.usages.length === 0 ? (
            <p className="muted">
              尚未接入任何运行策略或消费入口。你仍可以保存草稿、单独发布或下载此文件。
            </p>
          ) : (
            <div className="analysis-markdown-table" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th>消费模块</th>
                    <th>用途说明</th>
                    <th>类别</th>
                    <th>允许变量</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.usages.map((u, idx) => (
                    <tr key={idx}>
                      <td>
                        <code>{u.consumer}</code>
                      </td>
                      <td>{u.label}</td>
                      <td>{u.kind}</td>
                      <td>{u.variables && u.variables.length ? u.variables.join(", ") : "无"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
