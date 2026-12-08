// 宿主（DeerFlow 前端 core/extensions/contracts.ts）交给插件页面的上下文；这里只声明用得到的字段
export interface SurfaceContext {
  namespace: string;
  locale: string;
  settings: Readonly<Record<string, boolean | number | string>>;
  signal: AbortSignal;
  openConversation?: (threadId: string) => Promise<void>;
}

export interface PageProps {
  context: SurfaceContext;
}

/** 「进入 POD 对话」：以 pod-blanket 人设开一个新对话（网页上的会话列表里能找回来）。 */
export function openAgentChat(agent: string): void {
  window.location.assign(`/workspace/agents/${encodeURIComponent(agent)}/chats/new`);
}
