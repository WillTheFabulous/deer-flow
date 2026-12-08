// POD 工作台：从飞书 /pod 那张工作台卡开始，点按钮原地换卡片（和飞书一样），多一个「上一张」能退回去
import { useCallback, useEffect, useRef, useState } from "preact/hooks";

import { type CardResult, api } from "../api";
import { Card, type FormValues } from "../card/Card";
import type { JsonObject } from "../json";
import { type PageProps, openAgentChat } from "../surface";
import { Status, Toasts, errorText, isAbort, resultToast, useToasts } from "../ui";

const BACK_LIMIT = 20;

export function Workbench({ context }: PageProps) {
  const [card, setCard] = useState<JsonObject | null>(null);
  const [version, setVersion] = useState(0);
  const [back, setBack] = useState<JsonObject[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { toasts, push } = useToasts();
  const current = useRef<JsonObject | null>(null);

  const show = useCallback((next: JsonObject, remember: boolean) => {
    const previous = current.current;
    if (remember && previous) {
      setBack((stack) => [...stack.slice(-(BACK_LIMIT - 1)), previous]);
    }
    current.current = next;
    setCard(next);
    setVersion((value) => value + 1);
  }, []);

  const apply = useCallback(
    (result: CardResult, remember: boolean) => {
      push(resultToast(result));
      if (result.open_chat) {
        openAgentChat(result.open_chat);
        return;
      }
      if (result.card) {
        show(result.card, remember);
      }
    },
    [push, show],
  );

  const home = useCallback(
    async (remember: boolean) => {
      setBusy(true);
      setError(null);
      try {
        apply(await api.dashboard(context.signal), remember);
      } catch (err) {
        if (!isAbort(err)) setError(errorText(err));
      } finally {
        setBusy(false);
      }
    },
    [apply, context.signal],
  );

  useEffect(() => {
    void home(false);
  }, [home]);

  const onAction = useCallback(
    async (value: JsonObject, formValue: FormValues | null) => {
      setBusy(true);
      try {
        apply(await api.action(value, formValue, context.signal), true);
      } catch (err) {
        if (!isAbort(err)) push({ type: "error", content: errorText(err) });
      } finally {
        setBusy(false);
      }
    },
    [apply, context.signal, push],
  );

  const goBack = () => {
    const stack = [...back];
    const previous = stack.pop();
    if (!previous) return;
    setBack(stack);
    current.current = previous;
    setCard(previous);
    setVersion((value) => value + 1);
  };

  return (
    <div class="pod-page pod-workbench">
      <div class="pod-toolbar">
        <button type="button" class="pod-btn pod-btn-default" onClick={goBack} disabled={busy || back.length === 0}>
          上一张
        </button>
        <button type="button" class="pod-btn pod-btn-default" onClick={() => void home(true)} disabled={busy}>
          工作台首页
        </button>
        {busy ? <span class="pod-busy">处理中…</span> : null}
        <span class="pod-hint">按钮和飞书工作台一样；做完的结果照旧发飞书，只发给本人的也会出现在「POD 推送 · 我的」</span>
      </div>
      {error ? <Status tone="error" text={error} /> : null}
      {card ? (
        <Card key={version} card={card} onAction={(value, form) => void onAction(value, form)} busy={busy} onMissing={(message) => push({ type: "warning", content: message })} />
      ) : error ? null : (
        <Status text="正在打开工作台…" />
      )}
      <Toasts toasts={toasts} />
    </div>
  );
}
