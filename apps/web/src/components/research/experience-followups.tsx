"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { EXPERIENCE_FOLLOWUP_PREFIX } from "../../lib/experience-followups";
import type { ResearchReport } from "../../lib/research-api";
import { createPreparationPlan, fetchPreparationPlan, fetchRolePreparationContext, RoleApiError } from "../../lib/roles-api";
import { Button, Textarea } from "../ui/shadcn";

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
        setError("岗位要求已更新，请从当前岗位重新新建准备。");
        return;
      }
      const request = {
        role_id: role.id, role_revision: role.revision, role_sha256: role.content_sha256,
        profile_revision: profile.revision, profile_sha256: profile.content_sha256,
        ...(context.decisions_sha256 ? { decisions_sha256: context.decisions_sha256 } : {}),
        deliverables: original.snapshot.deliverables,
        time_budget_seconds: original.snapshot.time_budget_seconds,
        ...(original.snapshot.focus ? { focus: original.snapshot.focus } : {}),
        ...(original.snapshot.interview_date ? { interview_date: original.snapshot.interview_date } : {}),
        followup_task_id: taskId, followup_answers: selected,
      };
      const key = JSON.stringify(request);
      if (attempt.current?.key !== key) attempt.current = { key, id: crypto.randomUUID() };
      let draft;
      try {
        draft = await createPreparationPlan({ ...request, request_id: attempt.current.id });
      } catch (cause) {
        // A reused request id the server already bound to other settings can
        // never succeed, so one fresh id keeps the retry from dead-ending.
        if (!(cause instanceof RoleApiError && cause.code === "PREPARATION_REQUEST_ID_CONFLICT")) throw cause;
        attempt.current = { key, id: crypto.randomUUID() };
        draft = await createPreparationPlan({ ...request, request_id: attempt.current.id });
      }
      router.push(`/research/new?draftId=${encodeURIComponent(draft.id)}`);
    } catch (cause) {
      setError(cause instanceof RoleApiError && cause.status === 409
        ? "岗位、资料或追问已更新，请重新打开当前报告后再试。"
        : "暂时无法保存补充回答，请重试。");
    } finally { sending.current = false; setBusy(false); }
  }

  return <details id="experience-followups-section" className="min-w-0 rounded-card bg-paper [scroll-margin-top:20px]">
    <summary className="flex cursor-pointer list-none flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-6 py-4 text-13 marker:content-none [&::-webkit-details-marker]:hidden">
      <span className="text-15 font-(--weight-section) text-ink">补一段经历，生成新版报告</span>
      <span className="text-12 text-ink-muted">可选</span>
    </summary>
    <form className="border-t border-line-quiet px-6 pt-5 pb-6" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <fieldset className="m-0 grid min-w-0 gap-5 border-0 p-0" disabled={busy}>
        {questions.map(({ line, prompt }) => <label key={line} className="grid min-w-0 gap-2">
          <span className="text-13 leading-[1.6] text-ink">{prompt}</span>
          <Textarea rows={3} maxLength={400} value={answers[line] ?? ""}
            onChange={(event) => setAnswers({ ...answers, [line]: event.target.value })} />
        </label>)}
      </fieldset>
      {error ? <p className="mt-4 mb-0 text-13 text-danger" role="alert">{error}</p> : null}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <span className="text-12 text-ink-muted">{selected.length ? `已填写 ${selected.length} 项，保存后可审阅新版方案` : "任选一题补充后即可保存"}</span>
        <Button type="submit" disabled={busy || !selected.length}>
          {busy ? "正在保存…" : "保存补充并建立新版草案"}
        </Button>
      </div>
    </form>
  </details>;
}
