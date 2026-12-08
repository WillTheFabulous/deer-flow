// 飞书卡片（JSON 1.0）渲染器：只认 SUPPORTED_TAGS 这几种元素（和 backend/…/pod_web/card_tags.json 一致，测试核对）。
// 回调按钮把 value 交给 onAction；表单里的提交按钮把表单内输入框 / 勾选框的值作为 form_value 一起交（和飞书一样）。
import type { ComponentChildren } from "preact";
import { createContext } from "preact";
import { useContext, useMemo, useState } from "preact/hooks";

import { imageUrl, safeHref } from "../api";
import { type Json, type JsonObject, asArray, asNumber, asObject, asString, textOf } from "../json";
import { Markdown } from "./Markdown";

export const SUPPORTED_TAGS = [
  "action",
  "button",
  "checker",
  "column",
  "column_set",
  "fallback_text",
  "form",
  "hr",
  "img",
  "input",
  "lark_md",
  "markdown",
  "note",
  "plain_text",
] as const;

const TEMPLATES = new Set(["blue", "wathet", "turquoise", "green", "yellow", "orange", "red", "carmine", "violet", "purple", "indigo", "grey"]);

export type FormValues = Record<string, string | boolean>;
export type ActionHandler = (value: JsonObject, formValue: FormValues | null) => void;

interface CardEnv {
  onAction: ActionHandler | null;
  busy: boolean;
  onMissing: (message: string) => void;
}

interface FormEnv {
  values: FormValues;
  set: (name: string, value: string | boolean) => void;
  required: string[];
}

const CardContext = createContext<CardEnv>({ onAction: null, busy: false, onMissing: () => undefined });
const FormContext = createContext<FormEnv | null>(null);

function tagOf(node: JsonObject): string {
  return asString(node["tag"]) ?? "";
}

/** 表单里各字段的初始值（输入框的 default_value、勾选框的 checked）和必填的输入框。 */
function formDefaults(nodes: Json[]): { values: FormValues; required: string[] } {
  const values: FormValues = {};
  const required: string[] = [];
  const walk = (list: Json[]) => {
    for (const item of list) {
      const node = asObject(item);
      if (!node) continue;
      const name = asString(node["name"]);
      const tag = tagOf(node);
      if (tag === "input" && name) {
        values[name] = asString(node["default_value"]) ?? "";
        if (node["required"] === true) required.push(name);
      } else if (tag === "checker" && name) {
        values[name] = node["checked"] === true;
      }
      walk(asArray(node["elements"]));
      walk(asArray(node["columns"]));
    }
  };
  walk(nodes);
  return { values, required };
}

function Button({ node }: { node: JsonObject }) {
  const env = useContext(CardContext);
  const form = useContext(FormContext);
  const label = textOf(node["text"]) || "按钮";
  const kind = asString(node["type"]) ?? "default";
  const className = `pod-btn pod-btn-${kind === "primary" || kind === "danger" ? kind : "default"}`;
  const multi = asObject(node["multi_url"]);
  const rawUrl = asString(node["url"]) ?? asString(multi?.["pc_url"]) ?? asString(multi?.["url"]);
  if (rawUrl) {
    const href = safeHref(rawUrl);
    return href ? (
      <a class={className} href={href} target="_blank" rel="noopener noreferrer">
        {label}
      </a>
    ) : null;
  }
  const value = asObject(node["value"]);
  if (!value || !env.onAction) {
    return (
      <button type="button" class={className} disabled>
        {label}
      </button>
    );
  }
  const submit = asString(node["action_type"]) === "form_submit" && form !== null;
  const click = () => {
    if (!env.onAction) return;
    if (submit && form) {
      const missing = form.required.filter((name) => !String(form.values[name] ?? "").trim());
      if (missing.length) {
        env.onMissing("先把输入框填上再提交");
        return;
      }
      env.onAction(value, { ...form.values });
      return;
    }
    env.onAction(value, null);
  };
  return (
    <button type="button" class={className} disabled={env.busy} onClick={click}>
      {label}
    </button>
  );
}

function Input({ node }: { node: JsonObject }) {
  const form = useContext(FormContext);
  const name = asString(node["name"]) ?? "";
  const placeholder = textOf(node["placeholder"]);
  const maxLength = asNumber(node["max_length"]) ?? undefined;
  const multiline = asString(node["input_type"]) === "multiline_text";
  const value = form ? String(form.values[name] ?? "") : "";
  const onInput = (event: Event) => form?.set(name, (event.currentTarget as HTMLInputElement | HTMLTextAreaElement).value);
  if (multiline) {
    return <textarea class="pod-input" rows={asNumber(node["rows"]) ?? 2} placeholder={placeholder} maxLength={maxLength} value={value} onInput={onInput} />;
  }
  return <input class="pod-input" type="text" placeholder={placeholder} maxLength={maxLength} value={value} onInput={onInput} />;
}

function Checker({ node }: { node: JsonObject }) {
  const form = useContext(FormContext);
  const name = asString(node["name"]) ?? "";
  const [local, setLocal] = useState(node["checked"] === true);
  const checked = form ? form.values[name] === true : local;
  const toggle = () => (form ? form.set(name, !checked) : setLocal(!checked));
  return (
    <label class={`pod-checker${checked ? " is-checked" : ""}`}>
      <input type="checkbox" checked={checked} onChange={toggle} />
      <span class="pod-checker-text">
        <Markdown text={textOf(node["text"])} />
      </span>
    </label>
  );
}

function Form({ node }: { node: JsonObject }) {
  const elements = asArray(node["elements"]);
  const defaults = useMemo(() => formDefaults(elements), [node]);
  const [values, setValues] = useState<FormValues>(defaults.values);
  const env: FormEnv = {
    values,
    set: (name, value) => setValues((current) => ({ ...current, [name]: value })),
    required: defaults.required,
  };
  return (
    <FormContext.Provider value={env}>
      <div class="pod-form">{renderElements(elements)}</div>
    </FormContext.Provider>
  );
}

function Image({ node }: { node: JsonObject }) {
  const key = asString(node["img_key"]);
  if (!key) return null;
  const src = imageUrl(key);
  const alt = textOf(node["alt"]);
  return (
    <a class="pod-img" href={src} target="_blank" rel="noopener noreferrer" title="点开看大图">
      <img src={src} alt={alt} loading="lazy" />
    </a>
  );
}

function Columns({ node }: { node: JsonObject }) {
  const columns = asArray(node["columns"]).map(asObject).filter((column): column is JsonObject => column !== null);
  return (
    <div class={`pod-cols${columns.length > 2 ? " is-many" : ""}`}>
      {columns.map((column, index) => (
        <div key={index} class="pod-col" style={{ flexGrow: asNumber(column["weight"]) ?? 1 }}>
          {renderElements(asArray(column["elements"]))}
        </div>
      ))}
    </div>
  );
}

function Note({ node }: { node: JsonObject }) {
  return (
    <div class="pod-note">
      {asArray(node["elements"]).map((item, index) => {
        const child = asObject(item);
        if (!child) return null;
        return tagOf(child) === "img" ? <Image key={index} node={child} /> : <Markdown key={index} text={textOf(child)} />;
      })}
    </div>
  );
}

function Element({ node }: { node: JsonObject }): ComponentChildren {
  switch (tagOf(node)) {
    case "markdown":
    case "lark_md":
    case "plain_text":
      return <Markdown text={asString(node["content"]) ?? ""} />;
    case "hr":
      return <hr class="pod-hr" />;
    case "note":
      return <Note node={node} />;
    case "img":
      return <Image node={node} />;
    case "column_set":
      return <Columns node={node} />;
    case "column":
      return <div class="pod-col">{renderElements(asArray(node["elements"]))}</div>;
    case "action":
      return (
        <div class="pod-actions">
          {asArray(node["actions"]).map((item, index) => {
            const button = asObject(item);
            return button && tagOf(button) === "button" ? <Button key={index} node={button} /> : null;
          })}
        </div>
      );
    case "button":
      return (
        <div class="pod-actions">
          <Button node={node} />
        </div>
      );
    case "form":
      return <Form node={node} />;
    case "input":
      return <Input node={node} />;
    case "checker":
      return <Checker node={node} />;
    case "fallback_text":
      return null;
    default:
      return <div class="pod-unknown">（网页还不会显示这种卡片元素：{tagOf(node) || "无名"}）</div>;
  }
}

function renderElements(nodes: Json[]): ComponentChildren {
  return nodes.map((item, index) => {
    const node = asObject(item);
    return node ? <Element key={index} node={node} /> : null;
  });
}

export interface CardProps {
  card: JsonObject;
  onAction?: ActionHandler | null;
  busy?: boolean;
  onMissing?: (message: string) => void;
}

export function Card({ card, onAction = null, busy = false, onMissing = () => undefined }: CardProps) {
  const header = asObject(card["header"]);
  const title = textOf(header?.["title"]);
  const template = asString(header?.["template"]) ?? "blue";
  const env = useMemo<CardEnv>(() => ({ onAction, busy, onMissing }), [onAction, busy, onMissing]);
  return (
    <CardContext.Provider value={env}>
      <article class={`pod-card tpl-${TEMPLATES.has(template) ? template : "blue"}${busy ? " is-busy" : ""}`}>
        {title ? <header class="pod-card-header">{title}</header> : null}
        <div class="pod-card-body">{renderElements(asArray(card["elements"]))}</div>
      </article>
    </CardContext.Provider>
  );
}
