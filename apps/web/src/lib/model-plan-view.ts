import { createElement } from "react";
import type { ModelPlan } from "./research-api.ts";

// Pure, read-only presentation. It performs no fetching or state changes and
// renders server strings as text; the workbench owns the GET requests.
export default function ModelPlanView({ plan }: { plan: ModelPlan }) {
  const request = plan.snapshot.request;
  const revision = plan.snapshot.plan;
  const consent = revision.model_consent;
  const header = createElement("div", null,
    createElement("div", null,
      createElement("p", null, "持久计划"),
      createElement("h2", { id: "model-plan-heading" }, "方案审阅")),
    createElement("span", { className: "text-ink-muted" }, planStatusLabel(plan.plan_status)));
  const summary = createElement("dl", null,
    meta("任务状态", plan.task_status),
    meta("运行状态", plan.run_status),
    meta("版本", `v${plan.revision}`),
    meta("运行次数", String(plan.generation)),
    meta("计划摘要", plan.digest));
  const requestBlock = createElement("details", { open: true },
    createElement("summary", null, "原始资料与岗位"),
    createElement("p", { className: "mt-3 mb-0 text-20 font-(--weight-title) leading-(--line-heading) [overflow-wrap:anywhere]" }, request.goal),
    createElement("ul", null, request.profile.map((fact, index) =>
      createElement("li", { key: `fact-${index}` },
        createElement("strong", null, `资料 ${index + 1}：`),
        fact.statement,
        createElement("span", { className: "text-ink-muted" },
          fact.evidence_status === "self_reported" ? " · 个人自述" : " · 证据不足")))),
    createElement("p", null, createElement("strong", null, "岗位："), request.job.title, " · 用户粘贴原文"),
    createElement("pre", { className: "m-0 p-3 max-h-[320px] overflow-auto border border-line-quiet rounded-control bg-surface-row text-ink-secondary font-ui text-12 leading-[1.65] whitespace-pre-wrap" }, request.job.text),
    createElement("p", null, createElement("strong", null, "公开来源：")),
    createElement("ul", null, request.source_urls.map((url, index) =>
      createElement("li", { key: `source-${index}` }, url))),
    createElement("p", { className: "text-ink-muted" },
      `原始预算：检索 ${request.budget.max_rounds} 轮 · 资料 ${request.budget.max_results} 条 · 等待 ${request.budget.timeout_seconds} 秒`));
  const questions = createElement("details", { open: true },
    createElement("summary", null, "研究问题"),
    questionList("研究问题", revision.content.research_questions),
    questionList("待补证据与差距问题", revision.content.gap_questions),
    createElement("p", { className: "text-ink-muted" },
      `计划预算：检索 ${revision.content.budget.max_rounds} 轮 · 资料 ${revision.content.budget.max_results} 条 · 等待 ${revision.content.budget.timeout_seconds} 秒`));
  const consentBlock = createElement("details", { open: true },
    createElement("summary", null, "模型处理授权审阅"),
    createElement("p", { className: "text-ink-muted" },
      "以下为这份方案里已保存的授权信息，仅供核对；在本页确认不会生效。"),
    createElement("h3", null, "将发送的数据类别"),
    createElement("ul", null,
      consent.data_categories.map((category) => createElement("li", { key: category }, categoryLabel(category)))),
    createElement("h3", null, "处理与限制"),
    createElement("dl", null,
      meta("提供方", consent.processing.provider),
      meta("模型", consent.processing.model),
      meta("请求上限", String(consent.limits.request_limit)),
      meta("输入 token 上限", String(consent.limits.input_ceiling)),
      meta("输出 token 上限", String(consent.limits.output_ceiling)),
      meta("请求字节上限", String(consent.limits.payload_bytes)),
      meta("响应字节上限", String(consent.limits.response_bytes)),
      meta("网络截止时间", `${consent.limits.network_deadline_seconds} 秒`)),
    createElement("h3", null, "价格"),
    createElement("dl", null,
      meta("币种", consent.pricing.currency),
      meta("价格版本", consent.pricing.pricing_version),
      meta("输入价格", `${formatMicroCny(consent.pricing.input_micro_per_million)} / 百万 token`),
      meta("输出价格", `${formatMicroCny(consent.pricing.output_micro_per_million)} / 百万 token`),
      meta("固定费用", formatMicroCny(consent.pricing.fixed_micro)),
      meta("价格摘要", consent.pricing.pricing_sha256)),
    createElement("h3", null, "额度"),
    createElement("dl", null,
      meta("请求额度", String(consent.quota.request_limit)),
      meta("输入 token 额度", String(consent.quota.input_token_limit)),
      meta("输出 token 额度", String(consent.quota.output_token_limit)),
      meta("费用上限", formatMicroCny(consent.quota.cost_limit_micro))),
    createElement("h3", null, "有效期与授权"),
    createElement("dl", null,
      meta("有效开始", consent.valid_from),
      meta("有效截止", consent.expires_at),
      meta("授权账户", consent.authorization.account_id),
      meta("授权版本", consent.authorization.authorization_version),
      meta("授权摘要", consent.authorization.authorization_digest),
      meta("配置摘要", consent.config_digest)));
  const history = createElement("details", null,
    createElement("summary", null, `持久版本事件（${plan.history.length}）`),
    createElement("ol", null, plan.history.map((event) =>
      createElement("li", { key: event.seq },
        `${event.event_type} · v${event.payload.plan_revision} · ${event.created_at}`))));
  return createElement("section", { "aria-labelledby": "model-plan-heading" },
    header, summary, requestBlock, questions, consentBlock, history,
    createElement("p", { className: "block my-4 py-3 px-4 rounded-control bg-surface-row text-ink-secondary text-13 leading-normal" },
      "只读查看：当前工作台不能在这里新建、修改、确认或拒绝方案，也不会计费或启动执行。"));
}

function questionList(title: string, values: readonly string[]) {
  return createElement("div", null,
    createElement("h3", null, title),
    createElement("ul", null,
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
