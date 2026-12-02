"use client";
import { useState } from "react";

/**
 * Copies one identifier and reports a short, accessible result. The value is always a
 * server-issued id; the browser never sends it back as telemetry input.
 */
export function CopyValue({
  value,
  name,
  label = "复制",
  disabled = false,
}: {
  value: string;
  name: string;
  label?: string;
  disabled?: boolean;
}) {
  const [feedback, setFeedback] = useState<"idle" | "copied" | "failed">("idle");
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setFeedback("copied");
    } catch {
      setFeedback("failed");
    }
  }
  return (
    <>
      <button
        type="button"
        className="secondary compact"
        aria-label={name}
        disabled={disabled}
        onClick={() => void copy()}
      >
        {label}
      </button>
      {feedback !== "idle" && (
        <span role="status" className="muted">
          {feedback === "copied" ? "已复制" : "复制失败，请手动选择。"}
        </span>
      )}
    </>
  );
}
