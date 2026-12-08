// POD 推送：飞书「POD 推送」群和发给本人的消息，按发出去的样子原样显示（引擎发的时候记在 push_log 里）。
// 每 15 秒拉一次新的（标签页在后台时 60 秒）；开了「新推送提醒」时标签页不在前台也弹浏览器通知
import { useCallback, useEffect, useRef, useState } from "preact/hooks";

import { type FeedItem, type FeedScope, type KindCount, api, fileUrl } from "../api";
import { Card, type FormValues } from "../card/Card";
import { Markdown } from "../card/Markdown";
import { type JsonObject, asString } from "../json";
import { type PageProps, openAgentChat } from "../surface";
import { Status, Toasts, errorText, fileSize, isAbort, resultToast, shortTime, useToasts } from "../ui";

const POLL_VISIBLE_MS = 15_000;
const POLL_HIDDEN_MS = 60_000;
const NOTIFY_KEY = "pod-web.notify";
const NOTIFY_MAX = 3;
const SCOPES: { id: FeedScope; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "group", label: "推送群" },
  { id: "mine", label: "我的" },
];
const AUDIENCE: Record<FeedItem["audience"], string> = { group: "推送群", user: "发给我", chat: "其他会话" };

function notificationsAllowed(): boolean {
  return typeof Notification !== "undefined" && Notification.permission === "granted";
}

function notifyNew(items: FeedItem[]): void {
  if (!notificationsAllowed()) return;
  for (const item of items.slice(0, NOTIFY_MAX)) {
    new Notification(item.title || item.kind, { body: `${item.kind} · ${AUDIENCE[item.audience]}`, tag: `pod-push-${item.id}` });
  }
  if (items.length > NOTIFY_MAX) {
    new Notification(`还有 ${items.length - NOTIFY_MAX} 条新推送`, { body: "打开「POD 推送」看", tag: "pod-push-more" });
  }
}

function mergeNewest(incoming: FeedItem[], current: FeedItem[]): FeedItem[] {
  const seen = new Set(current.map((item) => item.id));
  return [...incoming.filter((item) => !seen.has(item.id)), ...current];
}

export function Feed({ context }: PageProps) {
  const [scope, setScope] = useState<FeedScope>("all");
  const [kind, setKind] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<FeedItem[]>([]);
  const [kinds, setKinds] = useState<KindCount[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notify, setNotify] = useState(() => localStorage.getItem(NOTIFY_KEY) === "1" && notificationsAllowed());
  const [results, setResults] = useState<Record<number, JsonObject>>({});
  const [busyId, setBusyId] = useState<number | null>(null);
  const { toasts, push } = useToasts();
  const itemsRef = useRef<FeedItem[]>([]);
  const notifyRef = useRef(notify);
  itemsRef.current = items;
  notifyRef.current = notify;

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 400);
    return () => window.clearTimeout(timer);
  }, [search]);

  const filters = { scope, kind: kind || undefined, q: query || undefined } as const;

  useEffect(() => {
    const controller = new AbortController();
    const stop = () => controller.abort();
    context.signal.addEventListener("abort", stop);
    setLoading(true);
    setError(null);
    api
      .feed(filters, controller.signal)
      .then((page) => {
        setItems(page.items);
        setHasMore(page.has_more);
      })
      .catch((err: unknown) => {
        if (!isAbort(err)) setError(errorText(err));
      })
      .finally(() => setLoading(false));
    api
      .kinds(scope, controller.signal)
      .then((body) => setKinds(body.kinds))
      .catch(() => undefined);
    let timer = 0;
    const poll = async () => {
      try {
        const newest = itemsRef.current[0]?.id ?? 0;
        const page = await api.feed({ ...filters, after: newest }, controller.signal);
        if (page.items.length) {
          setItems((current) => mergeNewest(page.items, current));
          if (notifyRef.current && document.visibilityState !== "visible") notifyNew(page.items);
        }
      } catch {
        // 下一轮再试
      }
      if (!controller.signal.aborted) {
        timer = window.setTimeout(poll, document.visibilityState === "visible" ? POLL_VISIBLE_MS : POLL_HIDDEN_MS);
      }
    };
    timer = window.setTimeout(poll, POLL_VISIBLE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
      context.signal.removeEventListener("abort", stop);
    };
  }, [scope, kind, query]);

  const loadMore = async () => {
    const last = items[items.length - 1];
    if (!last) return;
    setLoading(true);
    try {
      const page = await api.feed({ ...filters, before: last.id }, context.signal);
      setItems((current) => [...current, ...page.items.filter((item) => !current.some((known) => known.id === item.id))]);
      setHasMore(page.has_more);
    } catch (err) {
      if (!isAbort(err)) push({ type: "error", content: errorText(err) });
    } finally {
      setLoading(false);
    }
  };

  const toggleNotify = async () => {
    if (notify) {
      localStorage.removeItem(NOTIFY_KEY);
      setNotify(false);
      return;
    }
    if (typeof Notification === "undefined") {
      push({ type: "warning", content: "这个浏览器不支持通知" });
      return;
    }
    const permission = Notification.permission === "default" ? await Notification.requestPermission() : Notification.permission;
    if (permission !== "granted") {
      push({ type: "warning", content: "浏览器没允许通知：在地址栏左边的站点设置里打开" });
      return;
    }
    localStorage.setItem(NOTIFY_KEY, "1");
    setNotify(true);
    push({ type: "success", content: "开了：这个页面开着时，新推送会弹浏览器通知" });
  };

  const onAction = useCallback(
    async (id: number, value: JsonObject, formValue: FormValues | null) => {
      setBusyId(id);
      try {
        const result = await api.action(value, formValue, context.signal);
        push(resultToast(result));
        if (result.open_chat) {
          openAgentChat(result.open_chat);
          return;
        }
        const card = result.card;
        if (card) setResults((current) => ({ ...current, [id]: card }));
      } catch (err) {
        if (!isAbort(err)) push({ type: "error", content: errorText(err) });
      } finally {
        setBusyId(null);
      }
    },
    [context.signal, push],
  );

  return (
    <div class="pod-page pod-feed">
      <div class="pod-toolbar">
        <div class="pod-tabs" role="tablist">
          {SCOPES.map((item) => (
            <button key={item.id} type="button" role="tab" aria-selected={scope === item.id} class={`pod-tab${scope === item.id ? " is-active" : ""}`} onClick={() => setScope(item.id)}>
              {item.label}
            </button>
          ))}
        </div>
        <input class="pod-input pod-search" type="search" placeholder="搜货号、编号、标题" value={search} maxLength={40} onInput={(event) => setSearch((event.currentTarget as HTMLInputElement).value)} />
        <button type="button" class={`pod-btn ${notify ? "pod-btn-primary" : "pod-btn-default"}`} onClick={() => void toggleNotify()}>
          {notify ? "新推送提醒：开" : "新推送提醒：关"}
        </button>
      </div>
      {kinds.length ? (
        <div class="pod-chips">
          <button type="button" class={`pod-chip${kind === "" ? " is-active" : ""}`} onClick={() => setKind("")}>
            全部类型
          </button>
          {kinds.map((item) => (
            <button key={item.kind} type="button" class={`pod-chip${kind === item.kind ? " is-active" : ""}`} onClick={() => setKind(kind === item.kind ? "" : item.kind)}>
              {item.kind} {item.count}
            </button>
          ))}
        </div>
      ) : null}
      {error ? <Status tone="error" text={error} /> : null}
      {!error && !loading && items.length === 0 ? <Status text={scope === "mine" ? "还没有只发给你的推送（规格图、定制成图这类做好后会出现在这里）" : "这里还没有推送"} /> : null}
      <ol class="feed-list">
        {items.map((item) => (
          <li key={item.id} class="feed-item">
            <div class="feed-meta">
              <span class="feed-kind">{item.kind}</span>
              <span>{AUDIENCE[item.audience]}</span>
              <time dateTime={item.ts}>{shortTime(item.ts)}</time>
              {item.ok ? null : <span class="feed-failed">飞书没发出去：{item.error ?? "原因不明"}</span>}
            </div>
            <FeedBody item={item} busy={busyId === item.id} onAction={(value, form) => void onAction(item.id, value, form)} onMissing={(message) => push({ type: "warning", content: message })} />
            {results[item.id] ? (
              <div class="feed-result">
                <Card card={results[item.id] ?? {}} onAction={(value, form) => void onAction(item.id, value, form)} busy={busyId === item.id} />
              </div>
            ) : null}
          </li>
        ))}
      </ol>
      {hasMore ? (
        <div class="pod-more">
          <button type="button" class="pod-btn pod-btn-default" disabled={loading} onClick={() => void loadMore()}>
            {loading ? "加载中…" : "更早的推送"}
          </button>
        </div>
      ) : null}
      {loading && items.length === 0 && !error ? <Status text="正在加载推送…" /> : null}
      <Toasts toasts={toasts} />
    </div>
  );
}

function FeedBody({ item, busy, onAction, onMissing }: { item: FeedItem; busy: boolean; onAction: (value: JsonObject, form: FormValues | null) => void; onMissing: (message: string) => void }) {
  if (item.msg_type === "interactive") {
    return <Card card={item.content} onAction={onAction} busy={busy} onMissing={onMissing} />;
  }
  if (item.msg_type === "file" && item.file) {
    const key = item.file.key;
    return (
      <div class="pod-card tpl-grey feed-file">
        <span class="feed-file-label">文件</span>
        {key ? (
          <a href={fileUrl(key)} download={item.file.name}>
            {item.file.name}
          </a>
        ) : (
          <span>{item.file.name}</span>
        )}
        <span class="feed-file-size">{fileSize(item.file.size)}</span>
      </div>
    );
  }
  return (
    <div class="pod-card tpl-grey">
      <div class="pod-card-body">
        <Markdown text={asString(item.content["text"]) ?? item.title} />
      </div>
    </div>
  );
}
