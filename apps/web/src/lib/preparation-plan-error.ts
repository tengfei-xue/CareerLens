import { ApiError } from "./research-api.ts";

export function confirmationRejected(error: unknown): boolean {
  // The API checks the policy before writing the decision. A gateway error or
  // lost response, in contrast, needs an authoritative state read.
  return error instanceof ApiError && ((error.status >= 400 && error.status < 500) ||
    (error.status === 503 && error.code === "PREPARATION_MODEL_UNAVAILABLE"));
}

export function preparationPlanErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "PREPARATION_MODEL_UNAVAILABLE") {
      return "模型授权暂未就绪，方案已保留。请在模型配置中核对面试模型策略。";
    }
    if (error.code === "PLAN_AUTHORIZATION_DENIED") {
      return "当前模型授权已暂停，无法确认本版方案。方案与回答已保留，请联系维护者核对授权状态。";
    }
    if (error.code === "MODEL_QUOTA_EXCEEDED") {
      return "本次模型额度已用完，无法开始执行。方案与回答已保留，请联系维护者补充额度后重新确认。";
    }
    if (error.code === "INTERACTION_ANSWERS_REQUIRED") {
      return "还有待补充的岗位要求没有回答，回答后才能确认本版方案。";
    }
    if (error.code === "MODEL_CONSENT_INVALID") {
      return "本版方案绑定的模型授权已经更新，需要按当前授权重建方案后再确认。";
    }
    if (error.status === 409) return "方案版本或状态已变化，请重新读取并审阅后再确认。";
    if (error.status === 404) return "当前方案已不可用，请返回面试准备检查。";
    if (error.status === 403) return "当前账号没有执行这项操作的权限，方案与回答已保留。";
  }
  return "暂时无法读取当前方案，请检查连接后重试。";
}
