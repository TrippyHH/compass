export type Fields = Record<string, unknown>;
export type SetMeta = {
  name: string;
  description: string;
  purposes: string[];
  sampling_goal: string;
  tags: string[];
};
export type SetSummary = SetMeta & {
  setId: string;
  version: number;
  revision: number;
  status: "draft" | "frozen";
  createdAt: string;
  updatedAt: string;
  author: string;
  authorAvatarUrl?: string;
  count: number;
  confirmed: number;
  annotated: number;
  validation: number;
  test: number;
  difficulty: Record<string, number>;
  target?: number;
  method: string;
  unavailable: number;
};
export type SetCandidate = {
  caseId: string;
  caseVersion: number;
  sourceKind: string;
  externalId: string;
  question: string;
  history: { role: string; text: string; turn_id?: string }[];
  familyId: string;
  features: Fields;
};
export type SetMember = SetCandidate & {
  // 独立作答时清空特征，正常详情始终返回整数或未采集。
  features: Fields & { history_turns?: number | null };
  memberId: string;
  stratum: string;
  partition: "validation" | "test" | "unassigned";
  exposure: string;
  answerType?: string;
  annotated: boolean;
  status: "pending" | "submitted" | "returned" | "confirmed";
  confidence: string | null;
  requiredLevel: "Gold" | "Silver" | "manual";
  round: number;
  goldRevision: number;
  goldAnswer?: string;
  goldSource?: "proposal" | "revision";
  note: string;
};
export function historyTurns({
  sourceKind,
  history,
}: Pick<SetCandidate, "sourceKind" | "history">) {
  // 运行快照 v2 没有前文，兼容投影中的空数组表示未采集。
  if (sourceKind === "run" && !history.length) return null;
  return history.reduce((n, turn) => n + Number(turn.role === "user"), 0);
}
export function turnLabel(turns: number | null | undefined) {
  return turns == null ? "未采集" : turns + " 轮";
}
export function turnDistribution(rows: Pick<SetMember, "features">[]): [string, number][] {
  const counts = new Map<number | null, number>();
  for (const row of rows) {
    const turns = row.features.history_turns ?? null;
    counts.set(turns, (counts.get(turns) ?? 0) + 1);
  }
  return [...counts]
    .sort(([a], [b]) => (a ?? Infinity) - (b ?? Infinity))
    .map(([n, count]) => [turnLabel(n), count]);
}
export const testDimensions = [
  "scenes",
  "difficulty",
  "risk",
  "domain",
  "memory_dependency",
  "environment",
  "history_turns",
] as const;
export type TestDistribution = {
  confirmed: number;
  pending: number;
  buckets: Record<(typeof testDimensions)[number], [string, number][]>;
};
export type SetDetail = SetSummary & {
  testDistribution?: TestDistribution;
  members: SetMember[];
  versions: number[];
  plan: Fields;
  invocation: Fields;
  gaps: string[];
};
export type GoldDraft = { payload: Fields; evidenceRefs: string[]; reason: string };
export type MemberReview = {
  memberId: string;
  submitted: boolean;
  independent: string;
  canConfirm: boolean;
  readOnly: boolean;
  environment: Fields;
  script: Fields[];
  materials: { ref: string; text: string }[];
  proposal?: { proposalId: string; payload: Fields; evidenceRefs: string[]; checks: Fields[] };
  current?: GoldDraft;
  history: {
    action: string;
    actor: string;
    time: string;
    revision: number;
    note: string;
    payload?: Fields;
  }[];
  reason?: string;
  template: Fields;
};
export type SetResponse = {
  sets: SetSummary[];
  detail?: SetDetail;
  review?: MemberReview;
  candidates?: SetCandidate[];
};
export type SetCommand = {
  requestId: string;
  setId?: string;
  expectedRevision?: number;
  memberId?: string;
  version?: number;
  action:
    | "create"
    | "config"
    | "add"
    | "remove"
    | "annotate"
    | "partition"
    | "save"
    | "submit"
    | "return"
    | "revise"
    | "confirm"
    | "preflight"
    | "publish"
    | "copy"
    | "next";
  meta?: SetMeta;
  stratum?: string;
  environment?: Fields;
  script?: Fields[];
  caseIds?: string[];
  labels?: Fields;
  note?: string;
  memberIds?: string[];
  partition?: SetMember["partition"];
  independent?: string;
  draft?: GoldDraft;
  digest?: string;
  goldRevision?: number;
  proposalId?: string;
};
export type SetResult = {
  setId: string;
  revision: number;
  version: number;
  blockers?: string[];
  digest?: string;
};
