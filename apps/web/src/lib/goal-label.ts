// 概览与列表接口的目标字段是固定句式“围绕X整理本次面试准备内容”，
// 岗位名 X 通常已经在标题里出现，直接整句渲染就会重复同一句话。
const PREPARATION_GOAL = /^围绕(.+?)整理本次面试准备内容$/;

export function goalSubject(goal: string): string {
  const match = goal.trim().match(PREPARATION_GOAL);
  return match ? match[1]!.trim() : goal.trim();
}

// 目标只是标题里已有信息的复述时返回空串，调用方据此跳过这一行。
export function remainingGoal(goal: string, title: string): string {
  const subject = goalSubject(goal);
  const name = title.replace(/\s+/g, "");
  return name.length > 0 && name.includes(subject.replace(/\s+/g, "")) ? "" : subject;
}
