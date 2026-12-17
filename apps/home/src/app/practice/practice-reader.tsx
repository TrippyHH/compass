"use client";

import { useSearchParams } from "next/navigation";
import { assetUrl } from "@/lib/asset-url";
import { GuideFrame, isGuidePage } from "@/components/guide-frame";
import styles from "../resources/resources.module.css";

export function PracticeReader() {
  const params = useSearchParams();
  const page = params.get("page");
  const file = page && isGuidePage(page) ? page : "index.html";
  const section = params.get("section");
  const src =
    assetUrl(`/follow-along/${file}`) + (section ? "#" + encodeURIComponent(section) : "");
  return <GuideFrame className={styles.frame} src={src} title="Compass 跟随开发手册" />;
}
