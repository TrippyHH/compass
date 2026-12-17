type PerplexityResponse = {
  model: string; // 原样回显请求的 model，不能据此识别 latest 解析版本
  answers: Record<string, PerplexityAnswer>;
  usage: { input_tokens: number; output_tokens: number };
};
type PerplexityAnswer =
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string; confidence: number;
      probabilities: Record<string, number> }
  | { type: "score"; score: number; confidence: number;
      legend: Record<string, Content>; probabilities: Record<string, number> };

type PerplexityErrorResponse = {
  error: {
    message: string;
    type: string;
    code?: string | number | null;
    param?: string | null;
  };
}; // 只用于返回 JSON 的错误；404/405 可以空体，504 可以 HTML。
