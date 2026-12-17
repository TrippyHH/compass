import { ApplicationChart } from "./components/ApplicationChart";
import { useEffect, useState, useRef } from "react";
import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeRaw from "rehype-raw";
import { CodeBlock } from "./components/CodeBlock";
import { Button } from "./components/ui/button";
import { Icon } from "./components/Icon";
const contents = import.meta.glob("../content/*.md", {
  query: "?raw",
  import: "default",
  eager: true,
});
function textOf(node) {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  return node?.props ? textOf(node.props.children) : "";
}
export function Article({ article }) {
  const [filter, setFilter] = useState(""),
    [current, setCurrent] = useState(""),
    ref = useRef(null);
  const markdown = contents[`../content/${article.slug}.md`];
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) if (e.isIntersecting) setCurrent(e.target.id);
      },
      { rootMargin: "-80px 0px -65% 0px" },
    );
    ref.current.querySelectorAll("[id]").forEach((e) => observer.observe(e));
    return () => observer.disconnect();
  }, [article.slug]);
  const sections = article.sections.filter((section, index) => {
    const start = markdown.indexOf(`id="${section.id}"`);
    const next = article.sections[index + 1];
    const end = next ? markdown.indexOf(`id="${next.id}"`, start + 1) : markdown.length;
    const text = section.title + markdown.slice(Math.max(0, start), end < 0 ? undefined : end);
    return text.toLowerCase().includes(filter.toLowerCase());
  });
  return (
    <div className="article-shell container">
      <nav className="breadcrumbs" aria-label="面包屑">
        <a href="../index.html">课程目录</a>
        <Icon name="chevron_right" />
        <span>{article.title}</span>
      </nav>
      <div className="article-layout">
        <aside className="article-toc">
          <label htmlFor="toc-search">本页目录</label>
          <input
            id="toc-search"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="查找章节、字段或代码"
            type="search"
          />
          <nav aria-label="本页目录">
            {sections.map((s, i) => (
              <a
                key={s.id}
                href={`#${s.id}`}
                aria-current={current === s.id ? "location" : undefined}
              >
                {s.title}
              </a>
            ))}
            {!sections.length && <p>没有匹配章节</p>}
          </nav>
          <Button variant="ghost" onClick={() => window.print()}>
            <Icon name="print" />
            打印 / 保存 PDF
          </Button>
        </aside>
        <article ref={ref}>
          <header className="article-heading">
            <h1>{article.title}</h1>
            <p>{article.description}</p>
            <small>资料核对：{article.date}</small>
          </header>
          <div className="prose">
            <Markdown
              urlTransform={(url) => defaultUrlTransform(url.replace(/^\/(?!\/)/, "../"))}
              remarkPlugins={[remarkGfm]}
              rehypePlugins={[rehypeRaw]}
              components={{
                div({ node, children, ...props }) {
                  return props["data-chart"] ? (
                    <ApplicationChart id={props["data-chart"]} />
                  ) : (
                    <div {...props}>{children}</div>
                  );
                },
                pre({ children }) {
                  const code = Array.isArray(children) ? children[0] : children;
                  return (
                    <CodeBlock
                      text={textOf(children)}
                      language={code?.props?.className?.replace("language-", "") || "plaintext"}
                    />
                  );
                },
                table({ children }) {
                  return (
                    <div className="table-scroll" tabIndex={0}>
                      <table>{children}</table>
                    </div>
                  );
                },
                img({ node, ...props }) {
                  return <img {...props} loading="lazy" />;
                },
              }}
            >
              {markdown}
            </Markdown>
          </div>
          <nav className="article-next" aria-label="相关阅读">
            <a href="../playground/index.html">
              用真实请求验证
              <Icon name="arrow_forward" />
            </a>
            <a href="../index.html#chapters">返回课程目录</a>
          </nav>
        </article>
      </div>
    </div>
  );
}
