import type { ExecutionNode } from "@/contracts/execution-node";
import type { components } from "@/generated/api";

// 只从已核准的子任务根向下遍历，乱序更新也不会带入兄弟节点。
export function descendants(nodes: readonly ExecutionNode[], root: string) {
  const ids = new Set([root]);
  let before = 0;
  while (before !== ids.size) {
    before = ids.size;
    for (const n of nodes) if (n.parentId && ids.has(n.parentId)) ids.add(n.id);
  }
  return nodes.filter((n) => n.id !== root && ids.has(n.id));
}

export function childNodes(
  snapshot: components["schemas"]["ChildTrace"],
  live: readonly ExecutionNode[],
  cursor: string,
) {
  const root = snapshot.nodes.find(
    (n) => n.kind === "subagent" && n.subagent?.childRunId === snapshot.childRunId,
  );
  if (!root) return [];
  const merged = new Map(snapshot.nodes.map((n) => [n.id, n]));
  const [time, offset] = cursor.split("-").map(BigInt);
  const [stamp, index] = snapshot.seq.split("-").map(BigInt);
  if (time > stamp || (time === stamp && offset > index)) {
    for (const n of descendants(live, root.id)) {
      if ((merged.get(n.id)?.revision ?? 0) < n.revision) merged.set(n.id, n);
    }
  }
  return descendants([...merged.values()], root.id);
}
