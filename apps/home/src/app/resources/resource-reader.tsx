"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { MouseEvent as ReactMouseEvent } from "react";
import { ChevronRight, FileText, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { GuideFrame } from "@/components/guide-frame";
import { assetUrl } from "@/lib/asset-url";
import { interactiveResources } from "@/lib/interactive-resources";
import catalog from "@/lib/lesson-resources.json";
import styles from "./resources.module.css";

type LessonArtifact = {
  id: string;
  title: string;
  href: string;
  markdown?: { href: string };
};

const lessons = [
  ...interactiveResources,
  ...catalog.map((lesson) => ({
    ...lesson,
    artifacts: lesson.guide ? [...lesson.artifacts, lesson.guide] : lesson.artifacts,
  })),
];

function lessonLabel(number: number | string) {
  return number === "live-2" ? "直播第 2 课" : `第 ${number} 课`;
}

const narrowViewport = "(max-width: 700px)";

function subscribeViewport(onChange: () => void) {
  const media = window.matchMedia(narrowViewport);
  media.addEventListener("change", onChange);
  return () => media.removeEventListener("change", onChange);
}

function resourceHref(lesson: number | string, doc: string, section?: string) {
  const params = new URLSearchParams({ lesson: String(lesson), doc });
  if (section) params.set("section", section);
  return `?${params}`;
}

function isUnmodifiedClick(event: MouseEvent | ReactMouseEvent<HTMLAnchorElement>) {
  return (
    !event.defaultPrevented &&
    event.button === 0 &&
    !event.altKey &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey
  );
}

export function ResourceReader() {
  const params = useSearchParams();
  const selectedLesson = lessons.find((lesson) => String(lesson.number) === params.get("lesson"));
  const lesson = selectedLesson ?? lessons[0];
  const selectedArtifact = selectedLesson?.artifacts.find((item) => item.id === params.get("doc"));
  const activeDocument: LessonArtifact = selectedArtifact ?? lesson.artifacts[0];
  const { markdown } = activeDocument;
  const isGuide = activeDocument.id === "follow-along" || activeDocument.id === "practice-guide";
  const section = selectedArtifact ? params.get("section") : null;
  const documentUrl = assetUrl(activeDocument.href);
  const frameSrc = section ? `${documentUrl}#${section}` : documentUrl;
  const guideParams = new URLSearchParams();
  if (activeDocument.id === "practice-guide")
    guideParams.set("page", activeDocument.href.slice("/follow-along/".length));
  if (section) guideParams.set("section", section);
  const windowUrl = isGuide
    ? assetUrl(guideParams.size ? `/practice?${guideParams}` : "/practice")
    : frameSrc;
  const title = `${lessonLabel(lesson.number)} · ${lesson.title}`;
  const narrow = useSyncExternalStore(
    subscribeViewport,
    () => window.matchMedia(narrowViewport).matches,
    () => false,
  );
  const [navigationPreference, setNavigationPreference] = useState<boolean>();
  const navigationOpen = navigationPreference ?? !(narrow && selectedLesson);
  const currentBranch = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (navigationOpen && selectedLesson)
      currentBranch.current?.scrollIntoView({ block: "nearest" });
  }, [navigationOpen, selectedLesson]);

  const navigate = useCallback((href: string) => {
    if (window.location.search !== href || window.location.hash) {
      window.history.pushState(null, "", href);
    }
    if (window.matchMedia(narrowViewport).matches) setNavigationPreference(false);
  }, []);

  const followDocumentLinks = useCallback(
    (frame: HTMLIFrameElement | null) => {
      if (!frame) return;
      let current: Document | null = null;
      function follow(click: MouseEvent) {
        if (!isUnmodifiedClick(click)) return;
        const link = (click.target as Element | null)?.closest?.<HTMLAnchorElement>("a[href]");
        if (!link || link.hasAttribute("download") || (link.target && link.target !== "_self"))
          return;
        if (link.origin !== window.location.origin || link.pathname === current?.location.pathname)
          return;
        const nextLesson = lessons.find((item) =>
          item.artifacts.some(({ href }) => assetUrl(href) === link.pathname),
        );
        const nextArtifact = nextLesson?.artifacts.find(
          ({ href }) => assetUrl(href) === link.pathname,
        );
        if (!nextLesson || !nextArtifact) return;
        click.preventDefault();
        navigate(resourceHref(nextLesson.number, nextArtifact.id, link.hash.slice(1)));
      }
      function bind() {
        if (!frame || current === frame.contentDocument) return;
        current?.removeEventListener("click", follow);
        current = frame.contentDocument;
        current?.addEventListener("click", follow);
      }
      // An iframe restored from cache can finish loading before React mounts this reader.
      frame.addEventListener("load", bind);
      bind();
      return () => {
        frame.removeEventListener("load", bind);
        current?.removeEventListener("click", follow);
      };
    },
    [navigate],
  );

  return (
    <main id="main-content" className={styles.reader} data-navigation-open={navigationOpen}>
      <aside className={styles.sidebar} hidden={!navigationOpen}>
        <h1>课程资料</h1>
        <nav aria-label="课程资料树">
          {lessons.map((lesson) => (
            <details
              key={lesson.number}
              ref={lesson === selectedLesson ? currentBranch : undefined}
              open
              className={styles.branch}
            >
              <summary>
                <ChevronRight size={15} className={styles.chevron} />
                <span className={styles.lessonNumber}>{lessonLabel(lesson.number)}</span>
                <span className={styles.lessonTitle} title={lesson.title}>
                  {lesson.title}
                </span>
              </summary>
              <ul>
                {lesson.artifacts.map((artifact) => (
                  <li key={artifact.id}>
                    <a
                      href={resourceHref(lesson.number, artifact.id)}
                      aria-current={activeDocument.href === artifact.href ? "page" : undefined}
                      onClick={(event) => {
                        if (!isUnmodifiedClick(event)) return;
                        event.preventDefault();
                        navigate(event.currentTarget.search);
                      }}
                    >
                      <FileText size={15} />
                      <span>{artifact.title}</span>
                    </a>
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </nav>
      </aside>
      <section className={styles.document} aria-label={title}>
        <div className={styles.toolbar}>
          <button
            type="button"
            onClick={() => setNavigationPreference(!navigationOpen)}
            aria-label={navigationOpen ? "收起目录" : "展开目录"}
            aria-expanded={navigationOpen}
          >
            {navigationOpen ? <PanelLeftClose size={18} /> : <PanelLeftOpen size={18} />}
          </button>
          <span className={styles.currentTitle}>{title}</span>
          <a href={windowUrl} target="_blank" rel="noreferrer">
            新窗口
          </a>
          {lesson.number === "live-2" ? (
            <a
              href="https://github.com/shanggqm/compass/tree/main/docs/assets/live-02/jev-playground"
              target="_blank"
              rel="noreferrer"
            >
              实验源码
            </a>
          ) : lesson.number === 2 ? (
            <a
              href={assetUrl("/resources/lesson-02/agent-architecture-composer-skill.zip")}
              download
            >
              下载 Skill
            </a>
          ) : (
            <a href={documentUrl} download={`Compass-L${lesson.number}-${activeDocument.id}.html`}>
              {markdown ? "下载 HTML" : "下载"}
            </a>
          )}
          {markdown && (
            <a
              href={assetUrl(markdown.href)}
              download={`Compass-L${lesson.number}-${activeDocument.id}.md`}
            >
              下载 Markdown
            </a>
          )}
        </div>
        {isGuide ? (
          <GuideFrame src={frameSrc} title={activeDocument.title} className={styles.frame} />
        ) : (
          <iframe
            key={frameSrc}
            src={frameSrc}
            title={`${title} · ${activeDocument.title}`}
            className={styles.frame}
            ref={followDocumentLinks}
          />
        )}
      </section>
    </main>
  );
}
