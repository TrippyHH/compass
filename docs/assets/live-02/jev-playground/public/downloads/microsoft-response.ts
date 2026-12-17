// 下列为公开语义 + 兼容读取模型，不是 required/optional 的官方声明。
type MicrosoftResponseReadModel = {
  model: string;
  answers: Record<string, MicrosoftAnswerReadModel>;
  usage: { [key: string]: unknown }; // Learn 确认 usage；未给出完整字段约束
};
type MicrosoftAnswerReadModel =
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string;
      probabilities: Record<string, number>;
      confidence?: number }
  | { type: "score"; score: number;
      probabilities: Record<string, number>;
      confidence?: number; legend?: Record<string, string> };
// confidence / legend 的存在由微软站点文章检索摘要补充支持，
// 但完整 Reference 未公开，因此客户端暂按可缺失处理。
// usage.input_tokens / output_tokens 在预期 System One 形状中读取，
// 不能把客户端的宽松容错定义误称为厂商的正式 Schema。
