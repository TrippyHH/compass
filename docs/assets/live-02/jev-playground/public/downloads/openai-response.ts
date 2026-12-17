type OpenAIResponse = {
  model: string;
  answers: OpenAIAnswer[];
  usage: {
    input_tokens: number;
    input_tokens_details: { cache_write_tokens: number; cached_tokens: number };
    output_tokens: number;
    output_tokens_details: { reasoning_tokens: number };
    total_tokens: number;
  };
};
type OpenAIAnswer =
  | { type: "predicate"; name: string | null; probability: number }
  | { type: "choice"; name: string | null; choice: string | boolean;
      confidence: number;
      probabilities: { value: string | boolean; probability: number }[] }
  | { type: "score"; name: string | null; score: number; confidence: number;
      probabilities: { value: number; label: string; probability: number }[] }
  | { type: "refusal"; name: string | null };
// score 概率项的 value 是整数等级索引；所有 token 计数均为整数。
// 返回的 refusal 没有声明 reason / refusal 文本字段。
