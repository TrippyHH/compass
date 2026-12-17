type JevRequest = {
  model: string;
  state: Content;
  questions: Record<string, JevQuestion>;
  assets?: Record<string, ImageAsset>;
};

type JevQuestion =
  | { type: "noul";
      instructions?: Content | null;
      criteria?: { true?: Content | null; false?: Content | null } | null }
  | { type: "choice";
      instructions?: Content | null;
      criteria: Record<string, Content | null> }
  | { type: "score";
      instructions?: Content | null;
      criteria: Content[] }
  | { type: "box";
      instructions?: Content | null };

// OpenAPI 未把以下资产属性列入 required；但传图片必须满足媒介的语义条件。
type ImageAsset = {
  type?: "image";
  format?: "png" | "jpg" | "jpeg";
  data_base64?: string; // 纯 base64，而不是 data: URL
  part?: string;        // multipart 中的二进制 part 名；优先于 data_base64
};
