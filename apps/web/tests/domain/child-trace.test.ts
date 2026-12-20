import { expect, it } from "vitest";
import { childNodes } from "../../src/client/child-trace";
import type { ExecutionNode } from "../../src/contracts/execution-node";

function node(id: string, parentId: string | null, revision = 1): ExecutionNode {
  return {
    id,
    parentId,
    revision,
    kind: parentId ? "tool" : "subagent",
    title: id,
    status: "completed",
    startedAtMs: 1,
    endedAtMs: 2,
    dependsOn: [],
    display: { policy: "summary", language: "text" },
    ...(!parentId ? { subagent: { name: id, childRunId: id } } : {}),
  };
}

it("merges only newer descendants of the authorized child at the parent cursor", () => {
  const root = node("inventory", null);
  const initial = node("count", "inventory");
  const snapshot = {
    runId: "parent",
    childRunId: "inventory",
    seq: "10-2",
    nodes: [root, initial],
  };
  const live = [
    node("sales", null),
    node("secret", "sales"),
    node("plan", "count"),
    node("count", "inventory", 2),
  ];
  expect(childNodes(snapshot, live, "10-1")).toEqual([initial]);
  expect(childNodes(snapshot, live, "10-3").map((n) => [n.id, n.revision])).toEqual([
    ["count", 2],
    ["plan", 1],
  ]);
  expect(childNodes({ ...snapshot, childRunId: "sales" }, live, "11-0")).toEqual([]);
});
