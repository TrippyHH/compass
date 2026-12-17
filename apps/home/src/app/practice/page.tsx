import type { Metadata } from "next";
import { Suspense } from "react";
import { PracticeReader } from "./practice-reader";
import styles from "../resources/resources.module.css";

export const metadata: Metadata = {
  title: "跟随开发",
  description: "选择跟课路线，下载 Skill 和 Prompt 工具包，按课次跟随开发 Compass。",
};

export default function PracticePage() {
  return (
    <main id="main-content" className={styles.reader}>
      <Suspense>
        <PracticeReader />
      </Suspense>
    </main>
  );
}
