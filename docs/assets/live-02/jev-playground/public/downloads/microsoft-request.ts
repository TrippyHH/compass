// “官方示例可确认的安全子集”，不是微软公布的机器可读完整 JSON Schema。
type MicrosoftRequest = {
  model: string; // 自己的 Foundry deployment name
  state: string | JsonObject;
  questions: Record<string, MicrosoftQuestion>;
};
type MicrosoftQuestion =
  | { type: "noul"; instructions: string;
      criteria?: { true: string; false: string } }
  | { type: "choice"; instructions: string;
      criteria: Record<string, string> }
  | { type: "score"; instructions: string; criteria: string[] };
// 不把 state 数组、instructions/criteria 的 null / object / array、
// 省略 instructions 或单边 noul criteria，未经证据地扩展成微软支持。
