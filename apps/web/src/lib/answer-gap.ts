import { answerLabels, type TaskAnswer, type TaskQuestion } from "./task-interaction.ts";

/* 补充经历页的提交校验。用户真正会遇到的两种卡点是不同的：
   一题都没选，和选了「有相关经历」却没写做了什么。
   把它们当成同一件事，提示就会指向一个用户没做过的动作。 */
export type AnswerGap =
  | { kind: "none" }
  | { kind: "unanswered"; question: TaskQuestion; position: number; remaining: number }
  | { kind: "missing_detail"; question: TaskQuestion; position: number };

function answerFor(answers: TaskAnswer[], question: TaskQuestion): TaskAnswer | undefined {
  return answers.find((answer) => answer.question_id === question.id);
}

/* position 是这一批里的第几题（从 1 开始），与页面上显示的题号一致。
   requirement_line 是岗位原文里的行号，两者不同，混用会让用户找错题。 */
export function answerGap(questions: TaskQuestion[], answers: TaskAnswer[]): AnswerGap {
  const unanswered = questions.filter((question) => !answerFor(answers, question));
  if (unanswered.length > 0) {
    const position = questions.indexOf(unanswered[0]) + 1;
    return { kind: "unanswered", question: unanswered[0], position, remaining: unanswered.length };
  }
  for (const [index, question] of questions.entries()) {
    const answer = answerFor(answers, question);
    if (answer?.status === "has_experience" && !answer.detail.trim()) {
      return { kind: "missing_detail", question, position: index + 1 };
    }
  }
  return { kind: "none" };
}

export function answerGapMessage(gap: AnswerGap): string {
  if (gap.kind === "none") return "";
  if (gap.kind === "unanswered") {
    const more = gap.remaining > 1 ? `，共 ${gap.remaining} 题` : "";
    return `还有题目没有选择${more}。请先为第 ${gap.position} 题选一个实际情况：${answerLabels.has_experience}、${answerLabels.no_experience}、${answerLabels.unsure}或${answerLabels.skipped}都可以。`;
  }
  return `第 ${gap.position} 题选了「${answerLabels.has_experience}」，还没有写经历描述。请写下实际做过什么，或改为「${answerLabels.no_experience}」。`;
}