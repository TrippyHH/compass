"use client";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import type { components } from "@/generated/api";
import { Modal } from "./ui/dialog";
import { UiButton } from "./ui/button";
import { AnalysisMarkdown } from "./analysis-markdown";
type FileInfo = components["schemas"]["PublicArtifact"];
const denied =
  "当前账号无法读取这份技能产物。请联系工作区管理员确认产物关联指标、数据连接或文档的读取权限。";

// 不缓存上次授权的下载地址。每次操作重新读取并检查长度、内容摘要。
async function checked(href: string, file: FileInfo, signal: AbortSignal) {
  const response = await fetch(href, { signal, cache: "no-store", credentials: "same-origin" });
  if (!response.ok) throw new Error(response.status === 403 ? denied : "暂时无法读取产物。");
  const bytes = await response.arrayBuffer();
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), (v) =>
    v.toString(16).padStart(2, "0"),
  ).join("");
  if (bytes.byteLength !== file.byteSize || digest !== file.sha256)
    throw new Error("产物完整性校验失败，请刷新后重试。");
  return new Blob([bytes], { type: file.mediaType });
}

function rows(text: string, json: boolean): string[][] {
  if (json) {
    const parsed = JSON.parse(text);
    return Object.entries(parsed).map(([key, value]) => [key, JSON.stringify(value)]);
  }
  // 引号内的逗号、换行、转义引号均属于单元格。
  const result: string[][] = [];
  let row: string[] = [],
    cell = "",
    quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (ch === '"') {
      if (quoted && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else quoted = !quoted;
    } else if (!quoted && (ch === "," || ch === "\n")) {
      row.push(cell);
      cell = "";
      if (ch === "\n") {
        result.push(row);
        row = [];
      }
    } else if (ch !== "\r") cell += ch;
  }
  if (cell || row.length) result.push([...row, cell]);
  return result;
}
export function SkillArtifact({ href, file }: { href: string; file: FileInfo }) {
  const opener = useRef<HTMLButtonElement | null>(null);
  const [pending, setPending] = useState(false),
    [open, setOpen] = useState(false),
    [error, setError] = useState(""),
    [filter, setFilter] = useState("");
  const [content, setContent] = useState<string | string[][]>("");
  const [thumb, setThumb] = useState("");
  const png = file.mediaType === "image/png";
  const request = useRef<AbortController | null>(null);
  const preview = useRef("");
  useEffect(() => {
    const ctl = new AbortController();
    let url = "";
    if (png)
      checked(href, file, ctl.signal)
        .then((blob) => {
          if (!ctl.signal.aborted) {
            url = URL.createObjectURL(blob);
            setThumb(url);
          }
        })
        .catch(() => {});
    return () => {
      ctl.abort();
      request.current?.abort();
      URL.revokeObjectURL(url);
      URL.revokeObjectURL(preview.current);
    };
  }, [href, file, png]);
  function close() {
    request.current?.abort();
    setOpen(false);
    setPending(false);
    setContent("");
    URL.revokeObjectURL(preview.current);
  }
  async function read(button: HTMLButtonElement, download = false) {
    opener.current = button;
    request.current?.abort();
    const ctl = new AbortController();
    request.current = ctl;
    setError("");
    setFilter("");
    setPending(true);
    setContent("");
    setOpen(true);
    try {
      const blob = await checked(href, file, ctl.signal);
      if (ctl.signal.aborted) return;
      if (download) {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = file.name;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        setOpen(false);
      } else if (png) {
        preview.current = URL.createObjectURL(blob);
        setContent(preview.current);
      } else {
        const text = await blob.text();
        if (!ctl.signal.aborted)
          setContent(
            file.mediaType === "text/markdown"
              ? text
              : rows(text, file.mediaType === "application/json"),
          );
      }
    } catch (e) {
      if (!ctl.signal.aborted) {
        setThumb("");
        setError(e instanceof Error ? e.message : "产物读取失败。");
      }
    } finally {
      if (!ctl.signal.aborted) setPending(false);
    }
  }
  const label = file.name.split(".").at(-1)?.toUpperCase();
  return (
    <section className="skill-file" aria-label={"技能产物 " + file.name}>
      <small>
        {file.skillTitle} · {label} · {Math.ceil(file.byteSize / 1024)} KiB
      </small>
      <strong>{file.title || file.name}</strong>
      {thumb && <Image src={thumb} width={480} height={300} alt={file.name} unoptimized />}
      <div className="skill-actions">
        <button onClick={(e) => read(e.currentTarget)}>预览 {file.name}</button>
        <button onClick={(e) => read(e.currentTarget, true)}>下载 {file.name}</button>
      </div>
      {open && (
        <Modal title={file.name} open wide onClose={close} returnFocus={() => opener.current}>
          {pending ? (
            <p role="status">正在校验产物完整性并读取内容…</p>
          ) : error ? (
            <p role="alert">
              {error} <UiButton onClick={close}>关闭</UiButton>
            </p>
          ) : (
            <div className="skill-preview" role="region" aria-label="文件内容" tabIndex={0}>
              {Array.isArray(content) ? (
                <>
                  <input
                    aria-label="筛选产物"
                    placeholder="搜索表格内容"
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                  />
                  <table>
                    <tbody>
                      {content
                        .filter((row) => row.some((cell) => cell.includes(filter)))
                        .slice(0, 500)
                        .map((row, i) => (
                          <tr key={i}>
                            {row.map((cell, j) => (
                              <td key={j}>{cell}</td>
                            ))}
                          </tr>
                        ))}
                    </tbody>
                  </table>
                  <small>共 {content.length} 行，最多显示前 500 条匹配结果</small>
                </>
              ) : png ? (
                <Image src={content} width={1000} height={700} alt={file.name} unoptimized />
              ) : (
                <AnalysisMarkdown source={content} embedded />
              )}
            </div>
          )}
        </Modal>
      )}
    </section>
  );
}
