"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { EXPERIENCE_FOLLOWUP_PREFIX } from "../../lib/experience-followups";
import type { ResearchReport } from "../../lib/research-api";
import { createPreparationPlan, fetchPreparationPlan, fetchRolePreparationContext, RoleApiError } from "../../lib/roles-api";
import { Button } from "../ui/shadcn";

const PREFIX = EXPERIENCE_FOLLOWUP_PREFIX;

export default function ExperienceFollowups({ taskId, report }: { taskId: string; report: ResearchReport }) {
  const router = useRouter();
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef<{ key: string; id: string } | null>(null);
  const sending = useRef(false);
  const preparation = report.body_json.preparation;
  const roleId = report.role_id;
  if (report.body_json.adapter !== "deepseek-strict-preparation-report-v5" || !preparation || !roleId) return null;
  const questions = preparation.sections[0]?.items.flatMap((item) => {
    const action = item.actions.find((value) => value.startsWith(PREFIX));
    return item.answer_status === "has_experience" && action
      ? [{ line: item.requirement_line, prompt: action.slice(PREFIX.length).trim() }]
      : [];
  }).slice(0, 2) ?? [];
  if (!questions.length) return null;
  const selected = questions.flatMap(({ line }) => {
    const answer = answers[line]?.trim();
    return answer ? [{ line, answer }] : [];
  });

  async function save() {
    if (sending.current || !selected.length || !roleId || !preparation) return;
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      const [context, original] = await Promise.all([
        fetchRolePreparationContext(roleId), fetchPreparationPlan(preparation.draft_id),
      ]);
      const { role, profile } = context;
      if (original.snapshot.role.id !== role.id || original.snapshot.role.revision !== role.revision) {
        setError("岗位要求已更新，请从当前岗位新建准备。");
        return;
      }
      const request = {
        role_id: role.id, role_revision: role.revision, role_sha256: role.content_sha256,
        profile_revision: profile.revision, profile_sha256: profile.content_sha256,
        ...(context.decisions_sha256 ? { decisions_sha256: context.decisions_sha256 } : {}),
        deliverables: original.snapshot.deliverables,
        time_budget_seconds: original.snapshot.time_budget_seconds,
        followup_task_id: taskId, followup_answers: selected,
      };
      const key = JSON.stringify(request);
      if (attempt.current?.key !== key) attempt.current = { key, id: crypto.randomUUID() };
      const draft = await createPreparationPlan({ ...request, request_id: attempt.current.id });
      router.push(`/research/new?draftId=${encodeURIComponent(draft.id)}`);
    } catch (cause) {
      setError(cause instanceof RoleApiError && cause.status === 409
        ? "岗位、资料或追问已更新，请重新打开当前报告后再试。"
        : "暂时无法保存补充回答，请重试。");
    } finally { sending.current = false; setBusy(false); }
  }

  return <section className="my-6 [scroll-margin-top:20px]" id="experience-followups-section" aria-labelledby="experience-followups">
    <h2 id="experience-followups">补充你的经历</h2>
    <p>这些问题根据你此前的回答生成。任选一题补充，保存后可审阅新版准备方案。</p>
    <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <fieldset className="min-w-0 m-0 p-0 pb-5 border-0 border-b border-line last:border-b-0" disabled={busy}>
        {questions.map(({ line, prompt }) => <label key={line} className="flex flex-col gap-1 min-w-0">
          <span>{prompt}</span>
          <textarea className="w-full min-h-28 min-w-0 py-2 px-2 rounded-control border border-line-strong bg-paper text-ink text-13 leading-normal resize-y outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25" rows={3} maxLength={400} value={answers[line] ?? ""}
            onChange={(event) => setAnswers({ ...answers, [line]: event.target.value })} />
        </label>)}
      </fieldset>
      {error ? <p role="alert">{error}</p> : null}
      <Button type="submit" disabled={busy || !selected.length}>
        {busy ? "正在保存…" : "保存补充并建立新版草案"}
      </Button>
    </form>
  </section>;
}
