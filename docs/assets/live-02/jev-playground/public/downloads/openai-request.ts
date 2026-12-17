type OpenAIRequest = {
  model: "gpt-6-luna";
  input: string | InputItem[];
  questions: OpenAIQuestion[];
  prompt_cache_key?: string | null;
  prompt_cache_options?: {
    mode?: "implicit" | "explicit" | null;
    ttl?: "30m";
  } | null;
  safety_identifier?: string | null;
};
type Breakpoint = { mode: "explicit" };
type ImageDetail = "low" | "high" | "auto" | "original";
type InputText = {
  type: "input_text"; text: string;
  prompt_cache_breakpoint?: Breakpoint | null;
};
type InputImage = {
  type: "input_image"; image_url: string;
  detail?: ImageDetail | null;
  prompt_cache_breakpoint?: Breakpoint | null;
};
type InputJSON = { type: "input_json"; data: JsonObject | JsonObject[] };
type InputPart = InputText | InputImage | InputJSON;

type CallStatus = "in_progress" | "completed" | "incomplete";
type CallMetadata = { id?: string | null; status?: CallStatus | null };
type InputItem =
  | { role: "user"; content: string | InputPart[]; type?: "message" }
  | { role: "developer"; content: string | InputText[]; type?: "message" }
  | { role: "system"; content: string | InputText[]; type?: "message" }
  | { role: "assistant"; type?: "message";
      content: string | (
        { type: "output_text"; text: string } |
        { type: "refusal"; refusal: string }
      )[];
      phase?: "commentary" | "final_answer" | null }
  | (CallMetadata & {
      type: "function_call"; call_id: string; name: string;
      arguments: string; namespace?: string | null })
  | (CallMetadata & {
      type: "function_call_output"; call_id: string;
      output: string | (InputText | InputImage)[] })
  | (CallMetadata & {
      type: "custom_tool_call"; call_id: string; name: string;
      input: string; namespace?: string | null })
  | (CallMetadata & {
      type: "custom_tool_call_output"; call_id: string;
      output: string | (InputText | InputImage)[] });

// 问题指令的 parts 不能照搬输入 parts 的缓存断点字段。
type QuestionPart =
  | { type: "input_text"; text: string }
  | { type: "input_image"; image_url: string; detail?: ImageDetail | null }
  | InputJSON;
type Instructions = string | QuestionPart[];
type OpenAIQuestion =
  | { type: "predicate"; name?: string; instructions: Instructions }
  | { type: "choice"; name?: string; instructions: Instructions;
      choices: { value: string | boolean; description?: string }[] }
  | { type: "score"; name?: string; instructions: Instructions;
      levels: { label: string; description?: string }[] };
