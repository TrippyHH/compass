"use client";
import { useMemo, useState, useSyncExternalStore } from "react";
import { BookOpen, Database, Folder, ClipboardCheck, Play } from "lucide-react";
import { useDocumentSession } from "@/components/shell/session-boundary";
import type { PagePayload } from "@/contracts/page";
import { evalClient, type Scope } from "./client";
import { Pool, initial } from "./pool";
import { Dictionary } from "./dictionary";
import { Sets } from "./sets";
import "./evalops.css";
import "./sets.css";

const sections = [
  ["pool", "候选样本库", Database, ""],
  ["dictionary", "特征字典", BookOpen, ""],
  ["sets", "评测集", Folder, ""],
  ["rules", "评估标准", ClipboardCheck, "第 38 课开放评估标准和版本管理。"],
  ["jobs", "评测任务", Play, "批量评测任务将在后续课程开放。"],
] as const;
function listen(handler: () => void) {
  window.addEventListener("hashchange", handler);
  return () => window.removeEventListener("hashchange", handler);
}
function current() {
  return location.hash.slice(1);
}
function server() {
  return "pool";
}
export function EvalOpsPage({ scope }: { payload: PagePayload; scope: Scope }) {
  const session = useDocumentSession();
  const { tenantId, workspaceId } = scope;
  const client = useMemo(
    () => evalClient(session, { tenantId, workspaceId }),
    [session, tenantId, workspaceId],
  );
  const [state, setState] = useState(initial);
  const [tab, param, detailTab, version] = useSyncExternalStore(listen, current, server).split("/");
  const [id, title, , hint] = sections.find(([k]) => k === tab) ?? sections[0];
  return (
    <section className="evalops" aria-label="EvalOps">
      <nav aria-label="EvalOps 功能">
        {sections.map(([key, label, Icon]) => (
          <a key={key} href={"#" + key} aria-current={id === key ? "page" : undefined}>
            <Icon size={16} aria-hidden="true" />
            {label}
          </a>
        ))}
      </nav>
      {id === "pool" ? (
        <Pool client={client} state={state} change={setState} />
      ) : id === "dictionary" ? (
        <Dictionary active={param} client={client} />
      ) : id === "sets" ? (
        <Sets
          key={[tenantId, workspaceId, param, detailTab, version].join("/")}
          client={client}
          id={param}
          view={detailTab}
          version={version}
        />
      ) : (
        <div className="eval-empty">
          <h2>{title}</h2>
          <p>{hint}</p>
          <a href="#pool">返回候选样本库</a>
        </div>
      )}
    </section>
  );
}
