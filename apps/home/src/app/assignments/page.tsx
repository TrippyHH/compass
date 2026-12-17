import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { assignments } from "@/lib/assignments";
import s from "./assignments.module.css";

export const metadata: Metadata = {
  title: "课程作业",
  description: "按篇章查找作业原文、起始版本、质量要求和提交方式。",
};

export default function AssignmentsPage() {
  return (
    <main id="main-content" className={s.page}>
      <div className={s.inner}>
        <h1>课程作业</h1>
        <p className={s.intro}>
          点击作业标题，查看完整任务、质量要求和提交步骤。做 Compass
          作业时，请从下方指定的标签创建作业分支，保留自己的跟课进度。
        </p>
        <ul className={s.list}>
          {assignments.map(({ chapter, lessons, title, summary, baseline, submit, slug }) => (
            <li key={chapter}>
              <Link href={`/assignments/${slug}`}>
                <span className={s.chapter}>
                  {chapter}
                  <small>{lessons}</small>
                </span>
                <div>
                  <h2>{title}</h2>
                  <p>{summary}</p>
                </div>
                <dl>
                  <div>
                    <dt>起点</dt>
                    <dd>
                      <code>{baseline}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>提交</dt>
                    <dd>{submit}</dd>
                  </div>
                </dl>
                <ArrowRight aria-hidden="true" size={20} />
              </Link>
            </li>
          ))}
        </ul>
        <Link className={s.setup} href="/practice?page=library/setup-software.html">
          第 10 课环境练习 · 准备开发工具和数据库 <ArrowRight size={16} aria-hidden="true" />
        </Link>
      </div>
    </main>
  );
}
