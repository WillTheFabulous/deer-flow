// 飞书卡片 markdown（lark_md / markdown 组件）的子集：粗体、删除线、行内代码、链接、裸网址、<font color>、<at>，
// 按行分段，「- 」「· 」开头是列表、「1. 」开头是编号行。只解析成数据，渲染时一律当文字节点，不拼 HTML
import { safeHref } from "../api";

export type Inline =
  | { kind: "text"; text: string }
  | { kind: "bold" | "strike"; children: Inline[] }
  | { kind: "code"; text: string }
  | { kind: "link"; href: string | null; children: Inline[] }
  | { kind: "color"; color: string | null; children: Inline[] }
  | { kind: "mention"; text: string };

export type Block =
  | { kind: "line"; inline: Inline[] }
  | { kind: "bullet"; inline: Inline[] }
  | { kind: "ordered"; marker: string; inline: Inline[] }
  | { kind: "blank" };

const COLORS = new Set(["red", "green", "blue", "grey", "gray", "orange", "yellow", "purple", "carmine", "violet", "indigo", "wathet", "turquoise"]);

// 顺序就是优先级：链接、粗体、删除线、代码、字色、@、裸网址
const INLINE_RE =
  /\[([^\]\n]+)\]\(([^)\s]+)\)|\*\*([^*\n]+?)\*\*|~~([^~\n]+?)~~|`([^`\n]+)`|<font\s+color=['"]?([A-Za-z-]+)['"]?\s*>(.*?)<\/font>|<at\s+(?:id|user_id|open_id)=['"]?([\w-]+)['"]?\s*>\s*<\/at>|(https?:\/\/[^\s<>()（）\]]+)/g;

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  const pattern = new RegExp(INLINE_RE.source, "g");
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      out.push({ kind: "text", text: text.slice(last, match.index) });
    }
    const [whole, linkText, linkHref, bold, strike, code, color, colored, mention, url] = match;
    if (linkText !== undefined && linkHref !== undefined) {
      out.push({ kind: "link", href: safeHref(linkHref), children: parseInline(linkText) });
    } else if (bold !== undefined) {
      out.push({ kind: "bold", children: parseInline(bold) });
    } else if (strike !== undefined) {
      out.push({ kind: "strike", children: parseInline(strike) });
    } else if (code !== undefined) {
      out.push({ kind: "code", text: code });
    } else if (color !== undefined && colored !== undefined) {
      const name = color.toLowerCase();
      out.push({ kind: "color", color: COLORS.has(name) ? (name === "gray" ? "grey" : name) : null, children: parseInline(colored) });
    } else if (mention !== undefined) {
      out.push({ kind: "mention", text: mention === "all" ? "@所有人" : "@成员" });
    } else if (url !== undefined) {
      out.push({ kind: "link", href: safeHref(url), children: [{ kind: "text", text: url }] });
    } else {
      out.push({ kind: "text", text: whole });
    }
    last = match.index + whole.length;
  }
  if (last < text.length) {
    out.push({ kind: "text", text: text.slice(last) });
  }
  return out;
}

export function parseMarkdown(text: string): Block[] {
  const blocks: Block[] = [];
  for (const raw of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (!raw.trim()) {
      blocks.push({ kind: "blank" });
      continue;
    }
    const bullet = /^\s*[-•·]\s+(.*)$/.exec(raw);
    if (bullet) {
      blocks.push({ kind: "bullet", inline: parseInline(bullet[1] ?? "") });
      continue;
    }
    const ordered = /^\s*(\d{1,3})(?:[.)]\s+|、\s*)(.*)$/.exec(raw);
    if (ordered && ordered[2]) {
      blocks.push({ kind: "ordered", marker: `${ordered[1] ?? ""}.`, inline: parseInline(ordered[2]) });
      continue;
    }
    blocks.push({ kind: "line", inline: parseInline(raw) });
  }
  // 首尾的空行去掉，连续空行只留一个
  const trimmed = blocks.filter((block, index) => block.kind !== "blank" || (index > 0 && blocks[index - 1]?.kind !== "blank"));
  while (trimmed[0]?.kind === "blank") trimmed.shift();
  while (trimmed[trimmed.length - 1]?.kind === "blank") trimmed.pop();
  return trimmed;
}

/** 纯文字（通知、搜索用）。 */
export function plainText(inline: Inline[]): string {
  return inline
    .map((node) => {
      switch (node.kind) {
        case "text":
        case "code":
        case "mention":
          return node.text;
        default:
          return plainText(node.children);
      }
    })
    .join("");
}
