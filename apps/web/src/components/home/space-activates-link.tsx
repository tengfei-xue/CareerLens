"use client";

import type { KeyboardEvent } from "react";

/* 链接原生只响应 Enter。首页的流程条和日历格子都是可点区域，
   按要求两者都能触发：这里把 Space 映射成一次不带修饰键的点击，
   这样它走的是和鼠标点击完全相同的路径，不绕过 Next 的导航。 */
export function spaceActivatesLink(event: KeyboardEvent<HTMLAnchorElement>) {
  if (event.key !== " " && event.code !== "Space") return;
  event.preventDefault();
  event.currentTarget.click();
}
