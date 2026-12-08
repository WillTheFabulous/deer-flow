import type { ComponentChildren } from "preact";
import { useMemo } from "preact/hooks";

import { type Block, type Inline, parseMarkdown } from "./mdparse";

function renderInline(nodes: Inline[]): ComponentChildren {
  return nodes.map((node, index) => {
    switch (node.kind) {
      case "text":
        return node.text;
      case "bold":
        return <strong key={index}>{renderInline(node.children)}</strong>;
      case "strike":
        return <s key={index}>{renderInline(node.children)}</s>;
      case "code":
        return <code key={index}>{node.text}</code>;
      case "mention":
        return (
          <span key={index} class="md-mention">
            {node.text}
          </span>
        );
      case "color":
        return (
          <span key={index} class={node.color ? `md-color md-color-${node.color}` : undefined}>
            {renderInline(node.children)}
          </span>
        );
      case "link":
        return node.href ? (
          <a key={index} href={node.href} target="_blank" rel="noopener noreferrer">
            {renderInline(node.children)}
          </a>
        ) : (
          <span key={index}>{renderInline(node.children)}</span>
        );
    }
  });
}

function renderBlock(block: Block, index: number): ComponentChildren {
  switch (block.kind) {
    case "blank":
      return <div key={index} class="md-gap" />;
    case "bullet":
      return (
        <div key={index} class="md-line md-bullet">
          {renderInline(block.inline)}
        </div>
      );
    case "ordered":
      return (
        <div key={index} class="md-line md-ordered">
          <span class="md-marker">{block.marker}</span>
          <span>{renderInline(block.inline)}</span>
        </div>
      );
    case "line":
      return (
        <div key={index} class="md-line">
          {renderInline(block.inline)}
        </div>
      );
  }
}

export function Markdown({ text }: { text: string }) {
  const blocks = useMemo(() => parseMarkdown(text), [text]);
  return <div class="md">{blocks.map(renderBlock)}</div>;
}
