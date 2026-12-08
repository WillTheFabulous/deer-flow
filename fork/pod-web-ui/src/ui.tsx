import { useCallback, useEffect, useRef, useState } from "preact/hooks";

import type { Toast } from "./api";

export interface ToastItem extends Toast {
  id: number;
}

const TOAST_MS = 4000;

export function useToasts(): { toasts: ToastItem[]; push: (toast: Toast | null | undefined) => void } {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const next = useRef(1);
  const timers = useRef<number[]>([]);
  useEffect(
    () => () => {
      for (const timer of timers.current) window.clearTimeout(timer);
    },
    [],
  );
  const push = useCallback((toast: Toast | null | undefined) => {
    if (!toast || !toast.content) return;
    const id = next.current++;
    setToasts((current) => [...current.slice(-3), { ...toast, id }]);
    timers.current.push(window.setTimeout(() => setToasts((current) => current.filter((item) => item.id !== id)), TOAST_MS));
  }, []);
  return { toasts, push };
}

export function Toasts({ toasts }: { toasts: ToastItem[] }) {
  if (!toasts.length) return null;
  return (
    <div class="pod-toasts" role="status">
      {toasts.map((toast) => (
        <div key={toast.id} class={`pod-toast pod-toast-${toast.type}`}>
          {toast.content}
        </div>
      ))}
    </div>
  );
}

export function Status({ text, tone = "muted" }: { text: string; tone?: "muted" | "error" }) {
  return <p class={`pod-status pod-status-${tone}`}>{text}</p>;
}

// 推送时间一律按北京时间显示（和飞书、引擎的日期口径一致），不跟浏览器所在时区走
const TIME = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });

export function shortTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : TIME.format(date).replace(/\//g, "-");
}

export function fileSize(bytes: number | null): string {
  if (bytes === null) return "";
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)}KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`;
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** 飞书按钮回调先回的「正在…」进度提示：网页是等结果回来才换卡片的，有新卡片时就不弹它了（警告、出错照弹）。 */
export function resultToast(result: { toast?: Toast | null; card?: unknown }): Toast | null {
  const toast = result.toast ?? null;
  if (toast && result.card && toast.type === "info") return null;
  return toast;
}
