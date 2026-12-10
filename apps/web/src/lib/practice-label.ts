/* 岗位原文回答“为什么练”，instructions 的第一句才是“练什么”。
   列表行只显示动作本身；完成标准/检查方式属于展开后的细节。 */
const DETAIL_MARKER = /完成标准[：:]|完成检查[：:]|检查方式[：:]/;

export function practiceLine(item: { title: string; instructions: string }): string {
  const first = item.instructions.split("\n").map((line) => line.trim()).find(Boolean);
  if (!first) return fallbackTitle(item.title);
  const action = first.replace(/^练习[：:]\s*/, "").split(DETAIL_MARKER)[0]!.trim();
  return action || fallbackTitle(item.title);
}

/* 标题格式为“来源 · 正文”，没有来源时整体即正文。 */
export function fallbackTitle(title: string): string {
  const index = title.indexOf(" · ");
  return index > 0 ? title.slice(index + 3) : title;
}

/* 编辑表单预填用户视角的行动文本，与列表行显示一致。 */
export function editableTitle(item: { title: string; instructions: string }): string {
  return practiceLine(item);
}
