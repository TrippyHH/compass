type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type JsonObject = { [key: string]: Json };
// 下列 Content 不允许顶层 number / boolean / null；内部 JSON 值不限。
type Content = string | JsonObject | Json[];
