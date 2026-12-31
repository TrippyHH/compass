import { ApiError } from "@/client/request-scope";

export const kinds = {
  user_preference: "个人偏好",
  entity_alias: "实体别名",
  business_exception: "业务例外",
  action_tracking: "行动跟踪",
  decision_trace: "决策轨迹",
  analytical_heuristic: "分析经验",
};
export const sources = { explicit: "我主动交代", implicit: "对话自动提炼", manual_ui: "手动添加" };
export type Item = {
  id: string;
  content: string;
  memory_type: keyof typeof kinds;
  source_type: "explicit" | "manual_ui" | "implicit_run" | "implicit_goal";
  entity_tags: string[];
  version: number;
  source_session_id?: string;
  valid_from: string;
  valid_to: string | null;
};
export type Listing = { items: Item[]; analysis_href?: string; workspace_name?: string };
export type Action = { mode: "add" } | { mode: "edit" | "renew" | "delete"; item: Item };
export function problem(e: unknown) {
  return e instanceof ApiError ? e.message : "操作未完成，请检查网络后重试。";
}
