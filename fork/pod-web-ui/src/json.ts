// 卡片和接口返回都是不受信的 JSON：一律经这些取值函数读，类型不对就当没有
export type Json = string | number | boolean | null | Json[] | JsonObject;
export interface JsonObject {
  [key: string]: Json;
}

export function asObject(value: Json | undefined): JsonObject | null {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value : null;
}

export function asArray(value: Json | undefined): Json[] {
  return Array.isArray(value) ? value : [];
}

export function asString(value: Json | undefined): string | null {
  return typeof value === "string" ? value : null;
}

export function asNumber(value: Json | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** 文本对象（{tag: plain_text | lark_md, content}）里的字。 */
export function textOf(value: Json | undefined): string {
  const node = asObject(value);
  return asString(node?.["content"]) ?? asString(value) ?? "";
}
