import type { JsonObject } from "./json";

// 插件接口；上传走 /api/langgraph/ 前缀：nginx 只在这条路上把请求体放宽到 20M（/api/ 默认 1M），再改写成 /api/… 交给网关
const API = "/api/fork/pod";
const UPLOAD_API = "/api/langgraph/fork/pod";
const WEB_KEY_PREFIX = "web:";

export interface Toast {
  type: string;
  content: string;
}

export interface CardResult {
  toast?: Toast | null;
  card?: JsonObject;
  open_chat?: string;
  kind?: string | null;
}

export interface FeedItem {
  id: number;
  ts: string;
  kind: string;
  title: string;
  audience: "group" | "user" | "chat";
  msg_type: string;
  ok: boolean;
  error: string | null;
  content: JsonObject;
  file?: { name: string; size: number | null; key: string | null };
}

export interface FeedPage {
  items: FeedItem[];
  has_more: boolean;
}

export interface KindCount {
  kind: string;
  count: number;
}

export interface Me {
  user_id: string;
  is_admin: boolean;
  open_id: string | null;
  bound: boolean;
  limits: { upload_max_mb: number; upload_max_files: number; feed_page_size: number };
}

export interface IntakeResult {
  created: string[];
  existing: string[];
  failed?: { position: number; reason: string }[];
  not_started?: { seed_id: string; reason: string }[];
  card: JsonObject;
}

export type FeedScope = "all" | "group" | "mine";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function csrfToken(): string | null {
  for (const pair of document.cookie.split("; ")) {
    if (pair.startsWith("csrf_token=")) {
      return decodeURIComponent(pair.slice("csrf_token=".length));
    }
  }
  return null;
}

function detailOf(data: unknown, status: number): string {
  if (data !== null && typeof data === "object" && "detail" in data) {
    const detail = (data as { detail: unknown }).detail;
    if (typeof detail === "string" && detail) {
      return detail;
    }
  }
  if (status === 413) {
    return "文件太大了";
  }
  return `请求没成功（${status}）`;
}

async function call<T>(path: string, init: RequestInit = {}, base: string = API): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  const method = (init.method ?? "GET").toUpperCase();
  if (method !== "GET" && method !== "HEAD") {
    const token = csrfToken();
    if (token) {
      headers.set("X-CSRF-Token", token);
    }
  }
  const response = await fetch(`${base}${path}`, { ...init, headers, credentials: "include" });
  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    throw new ApiError(response.status, response.status === 401 ? "登录过期了：刷新页面重新登录" : detailOf(data, response.status));
  }
  return data as T;
}

function jsonBody(body: unknown, signal?: AbortSignal): RequestInit {
  return { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" }, signal: signal ?? null };
}

export const api = {
  me: (signal?: AbortSignal) => call<Me>("/me", { signal: signal ?? null }),
  feed: (params: { scope: FeedScope; before?: number; after?: number; kind?: string; q?: string }, signal?: AbortSignal) => {
    const query = new URLSearchParams({ scope: params.scope });
    if (params.before !== undefined) query.set("before", String(params.before));
    if (params.after !== undefined) query.set("after", String(params.after));
    if (params.kind) query.set("kind", params.kind);
    if (params.q) query.set("q", params.q);
    return call<FeedPage>(`/feed?${query.toString()}`, { signal: signal ?? null });
  },
  kinds: (scope: FeedScope, signal?: AbortSignal) => call<{ kinds: KindCount[] }>(`/feed/kinds?scope=${scope}`, { signal: signal ?? null }),
  dashboard: (signal?: AbortSignal) => call<CardResult>("/card/dashboard", { signal: signal ?? null }),
  action: (value: JsonObject, formValue: JsonObject | null, signal?: AbortSignal) => call<CardResult>("/card/action", jsonBody({ value, form_value: formValue }, signal)),
  quick: (text: string, signal?: AbortSignal) => call<CardResult>("/quick", jsonBody({ text }, signal)),
  intake: (file: File, position: number, total: number, signal?: AbortSignal) => {
    const form = new FormData();
    form.append("files", file);
    form.append("position", String(position));
    form.append("total", String(total));
    return call<IntakeResult>("/intake", { method: "POST", body: form, signal: signal ?? null }, UPLOAD_API);
  },
  customPhoto: (text: string, photo: File, signal?: AbortSignal) => {
    const form = new FormData();
    form.append("text", text);
    form.append("photo", photo);
    return call<CardResult>("/custom-photo", { method: "POST", body: form, signal: signal ?? null }, UPLOAD_API);
  },
};

/** 卡片里的图：web: 开头的是本机缩略图的签名令牌，其余是飞书的图片 key（网关代取）。 */
export function imageUrl(key: string): string {
  if (key.startsWith(WEB_KEY_PREFIX)) {
    return `${API}/files/${encodeURIComponent(key.slice(WEB_KEY_PREFIX.length))}`;
  }
  return `${API}/assets/image/${encodeURIComponent(key)}`;
}

export function fileUrl(key: string): string {
  return `${API}/assets/file/${encodeURIComponent(key)}`;
}

/** 卡片 markdown 里允许的链接：http(s) 和插件自己的下载地址，别的（javascript: 之类）只显示文字。 */
export function safeHref(href: string): string | null {
  const trimmed = href.trim();
  if (/^https?:\/\/[^\s]+$/i.test(trimmed)) {
    return trimmed;
  }
  if (trimmed.startsWith(`${API}/`) && !trimmed.includes("..")) {
    return trimmed;
  }
  return null;
}
