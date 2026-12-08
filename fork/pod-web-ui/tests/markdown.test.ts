import assert from "node:assert/strict";
import { test } from "node:test";

import { type Inline, parseInline, parseMarkdown, plainText } from "../src/card/mdparse";

test("粗体、链接、裸网址、行内代码", () => {
  const nodes = parseInline("**FLRP2384** 第一单 [打开表格](https://example.feishu.cn/base/x) 见 https://a.cn/b `code`");
  assert.deepEqual(nodes, [
    { kind: "bold", children: [{ kind: "text", text: "FLRP2384" }] },
    { kind: "text", text: " 第一单 " },
    { kind: "link", href: "https://example.feishu.cn/base/x", children: [{ kind: "text", text: "打开表格" }] },
    { kind: "text", text: " 见 " },
    { kind: "link", href: "https://a.cn/b", children: [{ kind: "text", text: "https://a.cn/b" }] },
    { kind: "text", text: " " },
    { kind: "code", text: "code" },
  ]);
});

test("不安全的链接只留文字", () => {
  for (const href of ["javascript:alert(1)", "data:text/html,x", "/workspace/x", "/api/fork/pod/../../api/v1/auth/logout"]) {
    const [node] = parseInline(`[点我](${href})`);
    assert.equal(node?.kind, "link");
    assert.equal((node as Extract<Inline, { kind: "link" }>).href, null, href);
  }
});

test("插件自己的下载链接可以点", () => {
  const [node] = parseInline("[IMG00001_羊驼](/api/fork/pod/files/abc.def?download=1)");
  assert.equal((node as Extract<Inline, { kind: "link" }>).href, "/api/fork/pod/files/abc.def?download=1");
});

test("HTML 一律当文字", () => {
  const text = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  assert.deepEqual(parseInline(text), [{ kind: "text", text }]);
});

test("字色和 @", () => {
  assert.deepEqual(parseInline("<font color='red'>停单</font><at id=all></at><font color=evil>x</font>"), [
    { kind: "color", color: "red", children: [{ kind: "text", text: "停单" }] },
    { kind: "mention", text: "@所有人" },
    { kind: "color", color: null, children: [{ kind: "text", text: "x" }] },
  ]);
});

test("分行、列表、编号；小数开头的行不是编号", () => {
  const blocks = parseMarkdown("\n**进度**\n- 拆解中 1\n· 出图 3/6\n1. 去选款\n3.14 件\n\n\n合计\n");
  assert.deepEqual(
    blocks.map((block) => (block.kind === "blank" ? "blank" : `${block.kind}:${plainText(block.inline)}`)),
    ["line:进度", "bullet:拆解中 1", "bullet:出图 3/6", "ordered:去选款", "line:3.14 件", "blank", "line:合计"],
  );
});
