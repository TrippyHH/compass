type JevResponse = {
  model: string;
  answers: Record<string, JevAnswer>;
  usage: { input_tokens: number; output_tokens: number };
};
type JevAnswer =
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string; confidence: number;
      probabilities: Record<string, number> }
  | { type: "score"; score: number; confidence: number;
      legend: Record<string, Content>; probabilities: Record<string, number> }
  | { type: "box";
      box: { top: number; bottom: number; left: number; right: number };
      confidence: number | null };
// number 表示 JSON 数值；usage 的两个计数在官方 Schema 中为 integer。
