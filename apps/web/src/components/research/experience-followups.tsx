"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { EXPERIENCE_FOLLOWUP_PREFIX } from "../../lib/experience-followups";
import type { ResearchReport } from "../../lib/research-api";
import { fetchPreparationPlan, fetchRolePreparationContext, RoleApiError } from "../../lib/roles-api";
import { preparationFields, preparationInput, submitPreparationDraft, type SetupDraft } from "../../lib/preparation-setup";
import { Button, Textarea } from "../ui/shadcn";

const PREFIX = EXPERIENCE_FOLLOWUP_PREFIX;

export default function ExperienceFollowups({ taskId, report }: { taskId: string; report: ResearchReport }) {
  const router = useRouter();
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [memoryBlocked, setMemoryBlocked] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef<SetupDraft["identity"]>(null);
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

  async function save(skipMemory = false) {
    if (sending.current || !selected.length || !roleId || !preparation) return;
    sending.current = true;
    setBusy(true);
    setMemoryBlocked(false);
    setError("");
    try {
      const [context, original] = await Promise.all([
        fetchRolePreparationContext(roleId), fetchPreparationPlan(preparation.draft_id),
      ]);
      const { role } = context;
      if (original.snapshot.role.id !== role.id || original.snapshot.role.revision !== role.revision ||
          original.snapshot.role.sha256 !== role.content_sha256) {
        setError("岗位要求已更新，请从当前岗位重新新建准备。");
        return;
      }
      const fields = preparationFields(original);
      if (skipMemory) fields.memory = [];
      const request = preparationInput(context, fields, {
        followup_task_id: taskId, followup_answers: selected,
      });
      const draft = await submitPreparationDraft(request, attempt.current, (next) => { attempt.current = next; });
      router.push(`/research/new?draftId=${encodeURIComponent(draft.id)}`);
    } catch (cause) {
      if (cause instanceof RoleApiError && ["MEMORY_SELECTION_STALE", "MEMORY_REUSE_DISABLED"].includes(cause.code ?? "")) {
        setError("原草案选用的经历已变更或关闭复用。可以先保存本次回答，再重新选择经历。");
        setMemoryBlocked(true);
        return;
      }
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
      {memoryBlocked ? <Button type="button" variant="secondary" disabled={busy || !selected.length}
        onClick={() => void save(true)}>只保存补充，清除原经历选择</Button> : null}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <span className="text-12 text-ink-muted">{selected.length ? `已填写 ${selected.length} 项，保存后可审阅新版方案` : "任选一题补充后即可保存"}</span>
        <Button type="submit" disabled={busy || !selected.length}>
          {busy ? "正在保存…" : "保存补充并建立新版草案"}
        </Button>
      </div>
    </form>
  </details>;
}
