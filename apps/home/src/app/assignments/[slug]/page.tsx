import { readFile } from "node:fs/promises";
import path from "node:path";
import Link from "next/link";
import { notFound } from "next/navigation";
import { marked } from "marked";
import { assignments } from "@/lib/assignments";
import s from "../assignments.module.css";

type Props = { params: Promise<{ slug: string }> };

export const dynamicParams = false;

export function generateStaticParams() {
  return assignments.map(({ slug }) => ({ slug }));
}

async function getAssignment({ params }: Props) {
  const { slug } = await params;
  return assignments.find((item) => item.slug === slug) ?? notFound();
}

export async function generateMetadata(props: Props) {
  const { title, summary } = await getAssignment(props);
  return { title, description: summary };
}

export default async function AssignmentPage(props: Props) {
  const { slug } = await getAssignment(props);
  const file = path.resolve(process.cwd(), "../../docs/assignments", slug, "README.md");
  const html = await marked.parse(await readFile(file, "utf8"));
  return (
    <main id="main-content" className={s.page}>
      <div className={s.brief}>
        <Link href="/assignments" className={s.setup}>
          ← 课程作业目录
        </Link>
        <article dangerouslySetInnerHTML={{ __html: html }} />
      </div>
    </main>
  );
}
