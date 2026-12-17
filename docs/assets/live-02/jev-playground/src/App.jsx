import { useState, useEffect, lazy, Suspense } from "react";
import { Button } from "./components/ui/button";
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogTitle,
  DialogDescription,
} from "./components/ui/dialog";
import { Icon } from "./components/Icon";
import { Home } from "./Home";
import { Components } from "./Components";
const Article = lazy(() => import("./Article").then((m) => ({ default: m.Article })));
const Playground = lazy(() => import("./Playground").then((m) => ({ default: m.Playground })));
const Lab = lazy(() => import("./Lab").then((m) => ({ default: m.Lab })));
import catalog from "../content/catalog.json";
export const links = [
  { title: "课程目录", href: "/index.html" },
  { title: "API 对照", href: "/topics/api-comparison.html" },
  { title: "应用场景", href: "/topics/applications.html" },
  { title: "调优方法", href: "/topics/tuning.html" },
  { title: "原理实验室", href: "/decision-output-lab/index.html" },
  { title: "Playground", href: "/playground/index.html" },
];
export function App({ path = "/", pageComponents = {} }) {
  const ArticlePage = pageComponents.Article || Article,
    PlaygroundPage = pageComponents.Playground || Playground,
    LabPage = pageComponents.Lab || Lab;
  const local = (href) => (article || isLab || isPlay ? ".." : ".") + href;
  const [search, setSearch] = useState(""),
    [open, setOpen] = useState(false);
  const article = catalog.find((a) => path === `/topics/${a.slug}.html`),
    isLab = path.includes("decision-output-lab"),
    isPlay = path.includes("playground");
  useEffect(() => {
    const key = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        setOpen(true);
      }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
  const matches = links.filter((l) => l.title.toLowerCase().includes(search.toLowerCase()));
  return (
    <>
      <a className="skip-link" href="#main">
        跳到正文
      </a>
      <header className="site-header">
        <a className="brand" href={local("/index.html")}>
          <span className="brand-mark">02</span>
          <span>
            企业级Agent工程架构实战营<small>Jev 与决策 AI</small>
          </span>
        </a>
        <nav aria-label="主导航">
          <a href={local("/index.html#chapters")}>课程目录</a>
          <a
            href={local("/decision-output-lab/index.html")}
            aria-current={isLab ? "page" : undefined}
          >
            原理实验室
          </a>
          <a href={local("/playground/index.html")} aria-current={isPlay ? "page" : undefined}>
            Playground
          </a>
        </nav>
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger asChild>
            <Button variant="outline" className="search-trigger" aria-label="搜索课程">
              <Icon name="search" />
              <span>搜索</span>
              <kbd>⌘ K</kbd>
            </Button>
          </DialogTrigger>
          <DialogContent>
            <DialogTitle>查找课程内容</DialogTitle>
            <DialogDescription className="sr-only">按主题名称搜索站内内容。</DialogDescription>
            <input
              aria-label="搜索主题"
              placeholder="API、场景、调优…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <div className="search-results">
              {matches.map((l) => (
                <a href={local(l.href)} key={l.href}>
                  {l.title}
                  <Icon name="arrow_forward" />
                </a>
              ))}
              {!matches.length && <p>没有匹配主题</p>}
            </div>
          </DialogContent>
        </Dialog>
      </header>
      <main id="main" tabIndex={-1}>
        <Suspense fallback={<div className="container empty-state">加载中…</div>}>
          {article ? (
            <ArticlePage article={article} />
          ) : isPlay ? (
            <PlaygroundPage />
          ) : isLab ? (
            <LabPage />
          ) : path.includes("components") ? (
            <Components />
          ) : (
            <Home />
          )}
        </Suspense>
      </main>
      <footer className="site-footer">
        <span>企业级Agent工程架构实战营</span>
        <a href={local("/index.html#chapters")}>直播课 02</a>
      </footer>
    </>
  );
}
