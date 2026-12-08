import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { SUPPORTED_TAGS } from "../src/card/Card";

// 打包后在 fork/pod-web-ui/.test-dist/ 下跑：往上三层是仓库根目录
const TAGS_FILE = new URL("../../../backend/app/channels/fork/pod_web/card_tags.json", import.meta.url);

test("渲染器认得的元素和网关的白名单一致", () => {
  const tags = (JSON.parse(readFileSync(TAGS_FILE, "utf8")) as { tags: string[] }).tags;
  assert.deepEqual([...SUPPORTED_TAGS].sort(), [...tags].sort());
});
