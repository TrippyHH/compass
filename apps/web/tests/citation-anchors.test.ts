import { createHash } from "node:crypto";
import { expect, it } from "vitest";
import { validAnchors } from "@/components/cited-answer";

it("按 Unicode 字符校验新旧引用，拒绝篡改和交叠区间", async () => {
  const text = "📈^[1]^与[2]";
  const message = {
    status: "completed",
    messageId: "msg",
    revision: 1,
    content: { text },
  } as Parameters<typeof validAnchors>[1];
  const index = {
    messageId: "msg",
    revision: 1,
    textDigest: createHash("sha256").update(text).digest("hex"),
    anchors: [
      { ordinal: 1, start: 1, end: 6 },
      { ordinal: 2, start: 7, end: 10 },
    ],
  } as Parameters<typeof validAnchors>[2];
  expect(await validAnchors(text, message, index)).toBe(true);
  expect(await validAnchors(text, message, { ...index, textDigest: "invalid" })).toBe(false);
  expect(
    await validAnchors(text, message, { ...index, anchors: [...index.anchors, ...index.anchors] }),
  ).toBe(false);
  index.anchors[0].ordinal = 3;
  expect(await validAnchors(text, message, index)).toBe(false);
});
