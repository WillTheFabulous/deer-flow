// POD 快捷：写法和飞书单聊一样（货号查款、规格图、销量、排队、定制），回同一张卡；传参考图登记（逐张传：
// 上传那条路一次最多 20M）；照片定制把照片和「定制 货号 尺寸 名字」一起交
import { useCallback, useEffect, useRef, useState } from "preact/hooks";

import { type Me, api } from "../api";
import { Card, type FormValues } from "../card/Card";
import { Markdown } from "../card/Markdown";
import type { JsonObject } from "../json";
import { type PageProps, openAgentChat } from "../surface";
import { Status, Toasts, errorText, isAbort, resultToast, useToasts } from "../ui";

const EXAMPLES = ["FLRP2384", "规格图 FLRP2384", "销量", "今日销量", "排队", "我的排队", "定制 FLRP2384 50x60 Emma"];
const RESULT_LIMIT = 20;

interface QuickResult {
  id: number;
  query: string;
  card: JsonObject;
}

interface UploadState {
  total: number;
  done: number;
  created: string[];
  existing: string[];
  problems: string[];
}

export function Quick({ context }: PageProps) {
  const [me, setMe] = useState<Me | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<QuickResult[]>([]);
  const [upload, setUpload] = useState<UploadState | null>(null);
  const [dragging, setDragging] = useState(false);
  const [photoText, setPhotoText] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const { toasts, push } = useToasts();
  const nextId = useRef(1);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api
      .me(context.signal)
      .then(setMe)
      .catch(() => undefined);
  }, [context.signal]);

  const addResult = useCallback((query: string, card: JsonObject) => {
    const id = nextId.current++;
    setResults((current) => [{ id, query, card }, ...current].slice(0, RESULT_LIMIT));
  }, []);

  const send = async (value: string) => {
    const command = value.trim();
    if (!command || busy) return;
    setBusy(true);
    try {
      const result = await api.quick(command, context.signal);
      push(resultToast(result));
      if (result.card) addResult(command, result.card);
      setText("");
    } catch (err) {
      if (!isAbort(err)) push({ type: "error", content: errorText(err) });
    } finally {
      setBusy(false);
    }
  };

  const onAction = useCallback(
    async (value: JsonObject, formValue: FormValues | null) => {
      setBusy(true);
      try {
        const result = await api.action(value, formValue, context.signal);
        push(resultToast(result));
        if (result.open_chat) {
          openAgentChat(result.open_chat);
          return;
        }
        if (result.card) addResult("（卡片上的按钮）", result.card);
      } catch (err) {
        if (!isAbort(err)) push({ type: "error", content: errorText(err) });
      } finally {
        setBusy(false);
      }
    },
    [addResult, context.signal, push],
  );

  const limits = me?.limits ?? { upload_max_mb: 20, upload_max_files: 30, feed_page_size: 30 };

  const uploadFiles = async (files: File[]) => {
    const images = files.filter((file) => file.type.startsWith("image/") || /\.(png|jpe?g|gif|webp)$/i.test(file.name));
    if (!images.length) {
      push({ type: "warning", content: "没有图片：只收 PNG / JPG / GIF / WEBP" });
      return;
    }
    const batch = images.slice(0, limits.upload_max_files);
    if (images.length > batch.length) {
      push({ type: "warning", content: `一次最多 ${limits.upload_max_files} 张，先传前 ${batch.length} 张` });
    }
    const state: UploadState = { total: batch.length, done: 0, created: [], existing: [], problems: [] };
    setUpload({ ...state });
    for (const [index, file] of batch.entries()) {
      const position = index + 1;
      if (file.size > limits.upload_max_mb * 1_000_000) {
        state.problems.push(`第 ${position} 张（${file.name}）超过 ${limits.upload_max_mb}MB`);
      } else {
        try {
          const result = await api.intake(file, position, batch.length, context.signal);
          state.created.push(...result.created);
          state.existing.push(...result.existing);
          for (const failed of result.failed ?? []) state.problems.push(`第 ${failed.position} 张（${file.name}）：${failed.reason}`);
          for (const late of result.not_started ?? []) state.problems.push(`${late.seed_id} 已登记，但拆解没开始（${late.reason}）：可以在 POD 对话里说「${late.seed_id} 重新拆解」`);
        } catch (err) {
          if (isAbort(err)) return;
          state.problems.push(`第 ${position} 张（${file.name}）：${errorText(err)}`);
        }
      }
      state.done = position;
      setUpload({ ...state, created: [...state.created], existing: [...state.existing], problems: [...state.problems] });
    }
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    void uploadFiles(Array.from(event.dataTransfer?.files ?? []));
  };

  const sendPhoto = async () => {
    if (!photo || !photoText.trim() || busy) {
      push({ type: "warning", content: "要先选照片，再写「定制 货号 尺寸 名字」" });
      return;
    }
    setBusy(true);
    try {
      const result = await api.customPhoto(photoText.trim(), photo, context.signal);
      if (result.card) addResult(`${photoText.trim()}（照片）`, result.card);
      setPhoto(null);
      setPhotoText("");
    } catch (err) {
      if (!isAbort(err)) push({ type: "error", content: errorText(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div class="pod-page pod-quick">
      {me && !me.bound ? <Status tone="error" text="你的账号还没绑定飞书：规格图、定制、传图这些要记在飞书账号名下，先在飞书机器人单聊里用 /connect 绑定" /> : null}
      <section class="pod-panel">
        <h2 class="pod-panel-title">快捷命令</h2>
        <form
          class="pod-quick-form"
          onSubmit={(event) => {
            event.preventDefault();
            void send(text);
          }}
        >
          <input class="pod-input" type="text" placeholder="和飞书单聊一样写：FLRP2384、规格图 A B C、销量、排队、定制 货号 尺寸 内容" value={text} maxLength={500} onInput={(event) => setText((event.currentTarget as HTMLInputElement).value)} />
          <button type="submit" class="pod-btn pod-btn-primary" disabled={busy || !text.trim()}>
            {busy ? "处理中…" : "发送"}
          </button>
        </form>
        <div class="pod-chips">
          {EXAMPLES.map((example) => (
            <button key={example} type="button" class="pod-chip" onClick={() => setText(example)}>
              {example}
            </button>
          ))}
        </div>
        <p class="pod-hint">规格图、定制成图做好后只发给你：飞书单聊照样收到，也会出现在「POD 推送 · 我的」。</p>
      </section>

      <section class="pod-panel">
        <h2 class="pod-panel-title">上传参考图</h2>
        <div
          class={`pod-drop${dragging ? " is-dragging" : ""}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => fileInput.current?.click()}
          role="button"
          tabIndex={0}
        >
          把参考图拖到这里，或点这里选图（一次最多 {limits.upload_max_files} 张，每张不超过 {limits.upload_max_mb}MB）。和在飞书单聊里只发图一样：登记后自动拆解、策划、出图，图出好进候选表。
          <input
            ref={fileInput}
            type="file"
            accept="image/png,image/jpeg,image/gif,image/webp"
            multiple
            hidden
            onChange={(event) => {
              const input = event.currentTarget as HTMLInputElement;
              void uploadFiles(Array.from(input.files ?? []));
              input.value = "";
            }}
          />
        </div>
        {upload ? <UploadSummary state={upload} /> : null}
      </section>

      <section class="pod-panel">
        <h2 class="pod-panel-title">照片定制</h2>
        <div class="pod-photo-form">
          <input class="pod-input" type="text" placeholder="定制 货号 尺寸 名字，如：定制 LMT0084 40x50 Max" value={photoText} maxLength={200} onInput={(event) => setPhotoText((event.currentTarget as HTMLInputElement).value)} />
          <label class="pod-btn pod-btn-default pod-file-pick">
            {photo ? `照片：${photo.name}` : "选客户照片"}
            <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" hidden onChange={(event) => setPhoto((event.currentTarget as HTMLInputElement).files?.[0] ?? null)} />
          </label>
          <button type="button" class="pod-btn pod-btn-primary" disabled={busy || !photo || !photoText.trim()} onClick={() => void sendPhoto()}>
            做定制成图
          </button>
        </div>
      </section>

      {results.length ? (
        <section class="pod-results">
          {results.map((result) => (
            <div key={result.id} class="pod-result">
              <div class="pod-result-query">{result.query}</div>
              <Card card={result.card} onAction={(value, form) => void onAction(value, form)} busy={busy} onMissing={(message) => push({ type: "warning", content: message })} />
            </div>
          ))}
        </section>
      ) : null}
      <Toasts toasts={toasts} />
    </div>
  );
}

function UploadSummary({ state }: { state: UploadState }) {
  const lines: string[] = [];
  lines.push(state.done < state.total ? `正在传第 ${state.done + 1} / ${state.total} 张…` : `${state.total} 张都传完了`);
  if (state.created.length) lines.push(`已登记 **${state.created.join("、")}**，后台在拆解：拆完自动策划裂变方向、直接出图，图出好进候选表。`);
  if (state.existing.length) lines.push(`${state.existing.join("、")} 之前登记过同一张图，没有重复登记。`);
  for (const problem of state.problems) lines.push(`- ${problem}`);
  return (
    <div class="pod-card tpl-blue pod-upload-summary">
      <div class="pod-card-body">
        <Markdown text={lines.join("\n")} />
      </div>
    </div>
  );
}
