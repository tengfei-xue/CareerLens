import { createElement } from "react";
import type { ModelPlan } from "./research-api.ts";

// Pure, read-only presentation. It performs no fetching or state changes and
// renders server strings as text; the workbench owns the GET requests.
export default function ModelPlanView({ plan }: { plan: ModelPlan }) {
  const request = plan.snapshot.request;
  const revision = plan.snapshot.plan;
  const consent = revision.model_consent;
  const header = createElement("div", { className: "section-heading" },
    createElement("div", null,
      createElement("p", { className: "eyebrow" }, "持久计划"),
      createElement("h2", { id: "model-plan-heading" }, "v2 模型计划审阅")),
    createElement("span", { className: "muted" }, planStatusLabel(plan.plan_status)));
  const summary = createElement("dl", { className: "task-meta model-plan-summary" },
    meta("任务状态", plan.task_status),
    meta("运行状态", plan.run_status),
    meta("版本", `v${plan.revision}`),
    meta("代次", String(plan.generation)),
    meta("计划摘要", plan.digest));
  const requestBlock = createElement("details", { open: true },
    createElement("summary", null, "原始资料与岗位"),
    createElement("p", { className: "report-goal" }, request.goal),
    createElement("ul", { className: "model-plan-list" }, request.profile.map((fact, index) =>
      createElement("li", { key: `fact-${index}` },
        createElement("strong", null, `资料 ${index + 1}：`),
        fact.statement,
        createElement("span", { className: "muted" },
          fact.evidence_status === "self_reported" ? " · 个人自述" : " · 证据不足")))),
    createElement("p", null, createElement("strong", null, "岗位："), request.job.title, " · 用户粘贴原文"),
    createElement("pre", { className: "plan-text" }, request.job.text),
    createElement("p", null, createElement("strong", null, "公开来源：")),
    createElement("ul", { className: "model-plan-list" }, request.source_urls.map((url, index) =>
      createElement("li", { key: `source-${index}` }, url))),
    createElement("p", { className: "muted" },
      `原始预算：${request.budget.max_rounds} 轮 / ${request.budget.max_results} 条 / ${request.budget.timeout_seconds} 秒`));
  const questions = createElement("details", { open: true },
    createElement("summary", null, "研究问题"),
    questionList("研究问题", revision.content.research_questions),
    questionList("待补证据与差距问题", revision.content.gap_questions),
    createElement("p", { className: "muted" },
      `计划预算：${revision.content.budget.max_rounds} 轮 / ${revision.content.budget.max_results} 条 / ${revision.content.budget.timeout_seconds} 秒`));
  const consentBlock = createElement("details", { open: true },
    createElement("summary", null, "模型处理授权审阅"),
    createElement("p", { className: "muted" },
      "以下为计划中持久化的授权元数据，只用于审阅；本页面不执行确认、费用或派发。"),
    createElement("h3", null, "将发送的数据类别"),
    createElement("ul", { className: "model-plan-list" },
      consent.data_categories.map((category) => createElement("li", { key: category }, categoryLabel(category)))),
    createElement("h3", null, "处理与限制"),
    createElement("dl", { className: "task-meta" },
      meta("提供方", consent.processing.provider),
      meta("模型", consent.processing.model),
      meta("请求上限", String(consent.limits.request_limit)),
      meta("输入 token 上限", String(consent.limits.input_ceiling)),
      meta("输出 token 上限", String(consent.limits.output_ceiling)),
      meta("请求字节上限", String(consent.limits.payload_bytes)),
      meta("响应字节上限", String(consent.limits.response_bytes)),
      meta("网络截止时间", `${consent.limits.network_deadline_seconds} 秒`)),
    createElement("h3", null, "价格"),
    createElement("dl", { className: "task-meta" },
      meta("币种", consent.pricing.currency),
      meta("价格版本", consent.pricing.pricing_version),
      meta("输入价格", `${formatMicroCny(consent.pricing.input_micro_per_million)} / 百万 token`),
      meta("输出价格", `${formatMicroCny(consent.pricing.output_micro_per_million)} / 百万 token`),
      meta("固定费用", formatMicroCny(consent.pricing.fixed_micro)),
      meta("价格摘要", consent.pricing.pricing_sha256)),
    createElement("h3", null, "额度"),
    createElement("dl", { className: "task-meta" },
      meta("请求额度", String(consent.quota.request_limit)),
      meta("输入 token 额度", String(consent.quota.input_token_limit)),
      meta("输出 token 额度", String(consent.quota.output_token_limit)),
      meta("费用上限", formatMicroCny(consent.quota.cost_limit_micro))),
    createElement("h3", null, "有效期与授权"),
    createElement("dl", { className: "task-meta" },
      meta("有效开始", consent.valid_from),
      meta("有效截止", consent.expires_at),
      meta("授权账户", consent.authorization.account_id),
      meta("授权版本", consent.authorization.authorization_version),
      meta("授权摘要", consent.authorization.authorization_digest),
      meta("配置摘要", consent.config_digest)));
  const history = createElement("details", null,
    createElement("summary", null, `持久版本事件（${plan.history.length}）`),
    createElement("ol", { className: "model-plan-history" }, plan.history.map((event) =>
      createElement("li", { key: event.seq },
        `${event.event_type} · v${event.payload.plan_revision} · ${event.created_at}`))));
  return createElement("section", { className: "model-plan-review", "aria-labelledby": "model-plan-heading" },
    header, summary, requestBlock, questions, consentBlock, history,
    createElement("p", { className: "notice" },
      "只读审阅：当前工作台不提供创建、修订、确认、拒绝、计费或派发操作。"));
}

function questionList(title: string, values: readonly string[]) {
  return createElement("div", null,
    createElement("h3", null, title),
    createElement("ul", { className: "model-plan-list" },
      values.map((value, index) => createElement("li", { key: `${title}-${index}` }, value))));
}
function meta(label: string, value: string) {
  return createElement("div", { key: label },
    createElement("dt", null, label),
    createElement("dd", null, value));
}
function planStatusLabel(value: ModelPlan["plan_status"]): string {
  return value === "pending_confirmation" ? "待确认" : value === "confirmed" ? "已确认" : "已拒绝";
}
function categoryLabel(value: string): string {
  const labels: Record<string, string> = {
    profile_facts: "个人经历与资料",
    job_description: "岗位原文",
    research_questions: "研究问题",
    sealed_source_evidence: "封存来源证据",
  };
  return labels[value] ?? "未识别类别";
}
function formatMicroCny(value: number): string {
  return `¥${(value / 1_000_000).toFixed(6).replace(/0+$/, "").replace(/\.$/, "")}`;
}
