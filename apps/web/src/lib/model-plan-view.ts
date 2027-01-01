import { formatMicroCny } from "./model-providers.ts";
import { createElement } from "react";
import type { ModelPlan } from "./research-api.ts";

// Pure, read-only presentation. It performs no fetching or state changes and
// renders server strings as text; the workbench owns the GET requests.
//
// This page exists so the user can decide whether to let the plan run. It shows
// what will be sent, to which model, at what cost and until when. Internal
// identifiers, byte/token ceilings, digests and version-event logs carry no
// decision value for the reader and are left out.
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
    meta("准备目标", request.goal),
    meta("岗位", request.job.title),
    meta("公开来源", `${request.source_urls.filter((url) => url.trim()).length} 份`));
  const requestBlock = createElement("details", { className: "disclosure", open: true },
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
      `检索 ${request.budget.max_rounds} 轮 · 资料 ${request.budget.max_results} 条`));
  const questions = createElement("details", { className: "disclosure", open: true },
    createElement("summary", null, "研究问题"),
    questionList("研究问题", revision.content.research_questions),
    questionList("待补证据与差距问题", revision.content.gap_questions),
    createElement("p", { className: "text-ink-muted" },
      `计划检索 ${revision.content.budget.max_rounds} 轮 · 资料 ${revision.content.budget.max_results} 条`));
  const consentBlock = createElement("details", { className: "disclosure", open: true },
    createElement("summary", null, "这次会怎么处理你的数据"),
    createElement("p", { className: "text-ink-muted" },
      "以下是这份方案里已保存的授权内容，供你核对；在本页操作不会生效。"),
    createElement("h3", null, "发送给模型的内容"),
    createElement("ul", null,
      consent.data_categories.map((category) => createElement("li", { key: category }, categoryLabel(category)))),
    createElement("h3", null, "模型与费用"),
    createElement("dl", null,
      meta("提供方", plan.byok_target?.provider ?? consent.processing.provider),
      meta("模型", plan.byok_target?.model ?? (consent.processing.provider === "custom" ? "需重新核对" : consent.processing.model)),
      plan.byok_target ? meta("接收域名", plan.byok_target.host) : null,
      meta("Token 上限", "输入 " + consent.limits.input_ceiling + " · 输出 " + consent.limits.output_ceiling),
      meta("最多调用", String(consent.quota.request_limit)),
      meta(consent.processing.provider === "custom" ? "平台折算额度（实际费用以服务商为准）" : "费用上限", formatMicroCny(consent.quota.cost_limit_micro)),
      meta("有效期", `${new Date(consent.valid_from).toLocaleString("zh-CN")} 至 ${new Date(consent.expires_at).toLocaleString("zh-CN")}`)));
  return createElement("section", { "aria-labelledby": "model-plan-heading" },
    header, summary, requestBlock, questions, consentBlock,
    createElement("p", { className: "block my-4 py-3 px-4 rounded-control bg-surface-row text-ink-secondary text-13 leading-normal" },
      "本页只供核对方案内容。确认或拒绝请在任务进度页操作，这里不会启动执行，也不会产生费用。"));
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
