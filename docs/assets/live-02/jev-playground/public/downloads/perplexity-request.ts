type PerplexityRequest = {
  model: string;
  state: Content;
  questions: Record<string, PerplexityQuestion>;
}; // 禁止未知顶层字段 additionalProperties: false

type PerplexityQuestion =
  | { type: "noul";
      instructions?: Content | null;
      criteria?: { true?: Content | null; false?: Content | null } | null }
  | { type: "choice";
      instructions?: Content | null;
      criteria: Record<string, Content | null> }
  | { type: "score";
      instructions?: Content | null;
      criteria: Content[] };
// noul 还必须满足 instructions / criteria 至少提供一个有效定义。
// state 内部可以嵌入下列对象；只接受 data URL，不抓取 HTTP(S) 图片。
type PerplexityImage = {
  type: "image_url";
  image_url: { url: string };
};
