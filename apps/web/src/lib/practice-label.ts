/* 岗位原文回答“为什么练”，instructions 的第一句才是“练什么”。
   列表行只显示动作本身；完成标准/检查方式属于展开后的细节。 */
const DETAIL_MARKER = /完成标准[：:]|完成检查[：:]|检查方式[：:]/;
const DETAIL_MARKER_SPLIT = /(完成标准[：:]|完成检查[：:]|检查方式[：:])/;

/* 旧版生成文案把内部提示写进了行动句。生成侧已不再产出，库里已存的行要在展示层还原。 */
const INTERNAL_CAVEAT = /这段自述不等于能力已验证。?/g;
const LEGACY_EXPERIENCE =
  /^你补充的经历：(.+)[。；;]\s*围绕自己的职责、技术选择与实际结果整理回答[；;]?/;
const USER_FACING_EXPERIENCE =
  (detail: string) => `围绕你补充的经历整理回答：${detail}，按自己的职责、技术选择与实际结果讲清，只讲真实做过的事。`;

function toUserFacing(line: string): string {
  const withoutCaveat = line.replace(INTERNAL_CAVEAT, "").replace(/[；;]\s*$/, "").trim();
  return withoutCaveat.replace(LEGACY_EXPERIENCE, (_match, detail: string) =>
    USER_FACING_EXPERIENCE(detail),
  );
}

export function practiceLine(item: { title: string; instructions: string }): string {
  const first = item.instructions.split("\n").map((line) => line.trim()).find(Boolean);
  if (!first) return fallbackTitle(item.title);
  const action = toUserFacing(
    first.replace(/^练习[：:]\s*/, "").split(DETAIL_MARKER)[0]!.trim(),
  );
  return action || fallbackTitle(item.title);
}

/* 列表行已经显示行动句，紧跟着的一行说明不能再把同一句抄一遍：
   只返回行动句之外的内容（完成检查、检查方式，以及后续各行）。 */
export function practiceDetail(item: { title: string; instructions: string }): string {
  const lines = item.instructions.split("\n").map((line) => line.trim()).filter(Boolean);
  if (!lines.length) return "";
  const [head, ...rest] = lines;
  const parts = head!.replace(/^练习[：:]\s*/, "").split(DETAIL_MARKER_SPLIT);
  const tail = parts.length > 1 ? parts.slice(1).join("").trim() : "";
  const action = practiceLine(item);
  return [tail, ...rest]
    .map((line) => toUserFacing(line))
    .filter((line) => line && line !== action)
    .join("\n");
}

/* 展开后的明细逐行归一，与列表行同一套口径，不把内部提示留给用户。 */
export function practiceInstructions(instructions: string): string {
  return instructions
    .split("\n")
    .map((line) => toUserFacing(line.trim()))
    .filter(Boolean)
    .join("\n");
}

/* 编辑表单里「具体行动」已经预填了行动句本身，说明框再把同一句抄一遍，
   用户看到的是同一句话出现两次。只保留行动句之外的补充（完成标准、检查方式等）。 */
export function practiceInstructionsBeyondAction(item: { title: string; instructions: string }): string {
  const action = practiceLine(item);
  return practiceInstructions(item.instructions)
    .split("\n")
    .filter((line) => line && line !== action)
    .join("\n");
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
