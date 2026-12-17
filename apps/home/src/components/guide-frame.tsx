"use client";

import { useRouter } from "next/navigation";
import { useCallback } from "react";
import { assetUrl } from "@/lib/asset-url";

export function isGuidePage(file: string) {
  return /^(?:lessons\/(?:index|lesson-\d+)|library\/[\p{L}\p{N}_（）-]+)\.html$/u.test(file);
}

type Props = { src: string; title: string; className: string };

export function GuideFrame({ src, title, className }: Props) {
  const router = useRouter();
  const bind = useCallback(
    (frame: HTMLIFrameElement | null) => {
      if (!frame) return;
      function connect() {
        const doc = frame?.contentDocument;
        if (!doc) return;
        const root = assetUrl("/follow-along/");
        for (const link of doc.querySelectorAll<HTMLAnchorElement>("a[href]")) {
          if (link.hasAttribute("download") || link.getAttribute("href")?.startsWith("#")) continue;
          if (link.origin !== window.location.origin) {
            link.target = "_blank";
            link.rel = "noopener";
            continue;
          }
          if (!link.pathname.startsWith(root)) continue;
          const file = decodeURIComponent(link.pathname.slice(root.length));
          if (file !== "index.html" && !isGuidePage(file)) continue;
          const params = new URLSearchParams();
          if (file !== "index.html") params.set("page", file);
          if (link.hash) params.set("section", decodeURIComponent(link.hash.slice(1)));
          const href = params.size ? `/practice?${params}` : "/practice";
          // Keep copied links and modified clicks inside Home as well.
          link.href = assetUrl(href);
          link.target = "_top";
          link.onclick = (event) => {
            if (event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey)
              return;
            event.preventDefault();
            router.push(href);
          };
        }
      }
      frame.addEventListener("load", connect);
      connect();
      return () => frame.removeEventListener("load", connect);
    },
    [router],
  );
  return (
    <iframe key={src} ref={bind} src={src} title={title} className={className} allowFullScreen />
  );
}
