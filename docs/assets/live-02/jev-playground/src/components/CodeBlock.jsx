import { useState } from "react";
import hljs from "highlight.js/lib/core";
import json from "highlight.js/lib/languages/json";
import typescript from "highlight.js/lib/languages/typescript";
import python from "highlight.js/lib/languages/python";
import bash from "highlight.js/lib/languages/bash";
import http from "highlight.js/lib/languages/http";
import { Button } from "./ui/button";
import { Icon } from "./Icon";
for (const [n, l] of Object.entries({
  json,
  typescript,
  javascript: typescript,
  python,
  bash,
  http,
}))
  hljs.registerLanguage(n, l);
export function CodeBlock({
  text = "",
  language = "json",
  label,
  raw = false,
}) {
  const [status, setStatus] = useState("");
  const highlighted =
    !raw && hljs.getLanguage(language)
      ? hljs.highlight(String(text), { language }).value
      : null;
  async function copy() {
    try {
      await navigator.clipboard.writeText(String(text));
      setStatus("已复制");
    } catch {
      setStatus("请选中复制");
    }
  }
  return (
    <div className="code-block">
      <div className="code-toolbar">
        <span>{label || language}</span>
        <Button variant="ghost" size="sm" onClick={copy} aria-label="复制代码">
          <Icon name="content_copy" />
          {status || "复制"}
        </Button>
      </div>
      <pre tabIndex={0}>
        {highlighted ? (
          <code dangerouslySetInnerHTML={{ __html: highlighted }} />
        ) : (
          <code>{text}</code>
        )}
      </pre>
    </div>
  );
}
