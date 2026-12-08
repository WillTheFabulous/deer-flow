// POD 网页端插件的浏览器模块（DeerFlow 插件 API v1）：侧栏三页，挂在 /workspace/extensions/pod/<页>
import type { FunctionComponent } from "preact";
import { render } from "preact";

import { Feed } from "./pages/Feed";
import { Quick } from "./pages/Quick";
import { Workbench } from "./pages/Workbench";
import css from "./styles.css";
import type { PageProps, SurfaceContext } from "./surface";

function mountPage(Page: FunctionComponent<PageProps>) {
  return (root: HTMLElement, context: SurfaceContext) => {
    const style = document.createElement("style");
    style.textContent = css;
    const container = document.createElement("div");
    container.className = "pod-root";
    root.append(style, container);
    render(<Page context={context} />, container);
    return {
      dispose() {
        render(null, container);
        container.remove();
        style.remove();
      },
    };
  };
}

export default {
  apiVersion: 1,
  module: "pod.v1",
  surfaces: [
    {
      id: "feed",
      slot: "page",
      title: "POD 推送",
      navigation: { label: "POD pushes", labelZh: "POD 推送", icon: "bell" },
      mount: mountPage(Feed),
    },
    {
      id: "workbench",
      slot: "page",
      title: "POD 工作台",
      navigation: { label: "POD workbench", labelZh: "POD 工作台", icon: "file-text" },
      mount: mountPage(Workbench),
    },
    {
      id: "quick",
      slot: "page",
      title: "POD 快捷",
      navigation: { label: "POD quick", labelZh: "POD 快捷", icon: "bookmark" },
      mount: mountPage(Quick),
    },
  ],
};
