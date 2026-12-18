"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Button } from "../../../components/ui/shadcn/button";
import PageHeader, { Surface, SurfaceHead } from "../../../components/ui/page-header";
import { AutoGrowTextarea, SelectField } from "../../../components/ui/form";
import { ErrorNotice } from "../../../components/ui/states";
import { createDiagnostic, type DiagnosticInput } from "../../../lib/diagnostic-api";
import { DIAGNOSTIC_FACT_LIMIT, DIAGNOSTIC_JOB_TEXT_LIMIT, diagnosticDraftFromRole, diagnosticFacts } from "../../../lib/diagnostic-prefill";
import { diagnosticJobId } from "../../../lib/diagnostic-advance";
import { fetchMemory, fetchMemorySuggestions, type MemoryFact, type MemorySuggestion } from "../../../lib/memory-api";
import { fetchRoles, type RoleRecord } from "../../../lib/roles-api";

const FIELD = "m-0 grid content-start gap-1.5 text-13 text-ink";
const LABEL = "font-(--weight-control) text-ink";
const HINT = "text-12 leading-[1.5] text-ink-muted";
const INPUT = "h-(--control-h) w-full rounded-control border border-line-strong bg-paper px-3 text-14 text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/35";
const TEXTAREA = "min-h-[120px] w-full resize-y rounded-control border border-line-strong bg-paper px-3 py-2.5 text-14 leading-[1.65] text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/35";
const CHOICE = "flex min-w-0 cursor-pointer items-start gap-3 border-b border-line-quiet px-0 py-3 last:border-b-0 has-checked:text-ink hover:bg-surface-row";
const CHOICE_INPUT = "mt-0.5 size-4 flex-none accent-action";

type LoadState = "loading" | "ready" | "roles_failed" | "memory_failed" | "empty";

export default function NewDiagnosticPage() {
  const router = useRouter();
  const [roles, setRoles] = useState<RoleRecord[]>([]);
  const [saved, setSaved] = useState<MemoryFact[]>([]);
  const [profileFacts, setProfileFacts] = useState<MemorySuggestion[]>([]);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [roleId, setRoleId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [company, setCompany] = useState("");
  const [location, setLocation] = useState("");
  const [jd, setJd] = useState("");
  const [roleFilled, setRoleFilled] = useState(false);
  const [facts, setFacts] = useState<string[]>([]);
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);

  /* 岗位原文和个人经历系统都已经有，进来先自动填好，用户只需要确认。
     读取失败时可以重新读取，不需要用户把已经保存过的经历再写一遍。 */
  const load = useCallback(async () => {
    setLoadState("loading");
    const [rolesResult, memoryResult, profileResult] = await Promise.allSettled([fetchRoles(), fetchMemory(0), fetchMemorySuggestions()]);
    const roleRows = rolesResult.status === "fulfilled" ? rolesResult.value.filter((item) => !item.archived) : [];
    setRoles(roleRows);
    const savedFacts = memoryResult.status === "fulfilled" ? memoryResult.value.facts : [];
    const suggestions = profileResult.status === "fulfilled" ? profileResult.value.suggestions : [];
    setSaved(savedFacts);
    setProfileFacts(suggestions);
    if (rolesResult.status === "rejected") { setLoadState("roles_failed"); return; }
    // 两样都没有：这不是读取失败，而是还没有可带入的内容，页面要说清下一步。
    if (!roleRows.length && !savedFacts.length && !suggestions.length) { setLoadState("empty"); return; }
    setLoadState(memoryResult.status === "rejected" && profileResult.status === "rejected" ? "memory_failed" : "ready");
    // 岗位 id 直接从地址栏读：渲染期不使用 useSearchParams，
    // 页面因此不需要 Suspense 边界，也不会在开发态被反复重载打断预填请求。
    const requestedRoleId = new URLSearchParams(window.location.search).get("roleId");
    const wanted = roleRows.find((item) => item.id === requestedRoleId) ?? roleRows[0];
    if (wanted) {
      const draft = diagnosticDraftFromRole(wanted);
      setRoleId(wanted.id); setTitle(draft.title); setCompany(draft.company ?? ""); setLocation(draft.location ?? ""); setJd(draft.description); setRoleFilled(true);
    }
    const reusable = diagnosticFacts({ saved: savedFacts, profile: suggestions });
    if (reusable.length) setFacts(reusable);
  }, []);

  useEffect(() => { void load(); }, [load]);

  function chooseRole(nextId: string) {
    const role = roles.find((item) => item.id === nextId);
    if (!role) return;
    const draft = diagnosticDraftFromRole(role);
    setRoleId(role.id); setTitle(draft.title); setCompany(draft.company ?? ""); setLocation(draft.location ?? ""); setJd(draft.description); setRoleFilled(true); setError("");
  }

  function toggleFact(statement: string) {
    const trimmed = statement.trim();
    setFacts((items) => {
      if (items.some((item) => item.trim() === trimmed)) return items.filter((item) => item.trim() !== trimmed);
      if (items.filter((item) => item.trim()).length >= DIAGNOSTIC_FACT_LIMIT) return items;
      return [...items.filter((item) => item.trim()), trimmed];
    });
    setError("");
  }

  const filled = facts.filter((item) => item.trim());
  const ready = !busy && loadState !== "loading" && Boolean(title.trim()) && Boolean(jd.trim()) && filled.length > 0 &&
    filled.every((item) => item.trim().length <= 500);
  /* 按钮被禁用时必须说清差什么：原来只会灰着，用户不知道还缺什么才能提交。 */
  const blockedReason = busy ? null
    : loadState === "loading" ? "正在读取已保存的岗位和经历…"
    : !title.trim() ? "还缺岗位名称"
    : !jd.trim() ? "还缺岗位描述"
    : !filled.length ? "至少需要一条经历才能对照"
    : filled.some((item) => item.trim().length > 500) ? "有一条经历超过了 500 字"
    : null;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current || !ready) return;
    lock.current = true; setBusy(true); setError("");
    const input: DiagnosticInput = {
      job: { job_id: diagnosticJobId(roleFilled ? roleId : null), title: title.trim(), text: jd.trim(), origin: "user_pasted_text", company: company.trim() || null, location: location.trim() || null },
      facts: filled.map((statement, index) => ({ fact_id: "fact-" + (index + 1), statement: statement.trim(),
        evidence_status: "self_reported" as const, excerpt: null, origin: "user_entered" as const })),
    };
    try {
      const created = await createDiagnostic(input);
      // 记下这次分析来自哪个已保存岗位，结果页去准备时直接带上。
      try {
        if (roleFilled && roleId) window.sessionStorage.setItem("careerlens:diagnostic-role:" + created.session_id, roleId);
        else window.sessionStorage.removeItem("careerlens:diagnostic-role:" + created.session_id);
      } catch { /* 存储不可用时结果页退回岗位选择，不影响分析本身。 */ }
      router.push("/diagnostics/" + created.session_id);
    }
    catch { setError("岗位分析服务暂时不可用或输入无效。你填写的内容已保留，请检查后重试。"); lock.current = false; setBusy(false); }
  }

  const submitButton = <Button type="submit" form="diagnostic-new-form" disabled={!ready}>{busy ? "正在抽取要求…" : "提交并抽取要求"}</Button>;
  const extraFacts = [
    ...saved.filter((fact) => fact.status === "active" && !filled.includes(fact.statement.trim())).map((fact) => fact.statement),
    ...profileFacts.filter((item) => item.source !== "profile_target" && item.source !== "task_answer" && !filled.includes(item.statement.trim())).map((item) => item.statement),
  ];

  return <div className="flex min-w-0 flex-1 flex-col *:min-w-0">
    <PageHeader title="分析一个目标岗位"
      note={loadState === "empty"
        ? "还没有保存过岗位和经历。先添加一个目标岗位，之后每次分析都会自动带入原文，不用再粘贴。"
        : "系统会自动带入已保存的岗位原文和个人经历，你确认无误即可提交；也可以直接改成这次要分析的内容。"} />
    {error ? <ErrorNotice>{error}</ErrorNotice> : null}
    {loadState === "empty" ? <div className="mb-5 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-card bg-paper px-6 py-5">
      <Button asChild><Link href="/roles">添加目标岗位</Link></Button>
      <Button variant="secondary" asChild><Link href="/profile">填写个人背景</Link></Button>
      <span className="text-13 leading-[1.6] text-ink-secondary">也可以直接在下面填写这次要分析的内容。</span>
    </div> : null}
    {loadState === "roles_failed" ? <ErrorNotice title="已保存的岗位暂时读不到" actions={<Button variant="secondary" type="button" onClick={() => void load()}>重新读取</Button>}>可以直接填写下面的岗位信息，提交不受影响。</ErrorNotice> : null}
    {loadState === "memory_failed" ? <ErrorNotice title="已保存的经历暂时读不到" actions={<Button variant="secondary" type="button" onClick={() => void load()}>重新读取</Button>}>可以先重新读取；仍然读不到时，在下面填写这次要对照的经历。</ErrorNotice> : null}
    <form id="diagnostic-new-form" className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,420px)]" onSubmit={submit}>
      <Surface labelledBy="diagnostic-job-heading" className="flex flex-col">
        <SurfaceHead id="diagnostic-job-heading" title="岗位信息"
          note={roleFilled ? "已从目标岗位带入，可以直接修改。" : "填写这次要分析的岗位原文。"} />
        {roles.length > 1 ? <div className="pb-4">
          <SelectField label="换一个已保存的岗位" value={roleId ?? ""} onChange={(event) => chooseRole(event.target.value)}>
            {roles.map((role) => <option key={role.id} value={role.id}>{role.title}{role.company ? ` · ${role.company}` : ""}</option>)}
          </SelectField>
        </div> : null}
        <div className="flex min-w-0 flex-1 flex-col gap-4">
          <label className={FIELD}>
            <span className={LABEL}>岗位名称</span>
            <input className={INPUT} id="diagnostic-title" maxLength={120} value={title} required placeholder="例如：Java 后端工程师 · 某公司"
              onChange={(event) => { setTitle(event.target.value); setRoleFilled(false); }} />
          </label>
          <label className={FIELD}>
            <span className={LABEL}>岗位描述</span>
            <AutoGrowTextarea className={`${TEXTAREA} min-h-[300px]`} id="diagnostic-jd" maxLength={DIAGNOSTIC_JOB_TEXT_LIMIT} value={jd} required placeholder="粘贴完整的招聘要求原文"
              onChange={(event) => { setJd(event.target.value); setRoleFilled(false); }} />
          </label>
        </div>
      </Surface>
      <Surface labelledBy="diagnostic-facts-heading" className="flex flex-col">
        <SurfaceHead id="diagnostic-facts-heading" title="个人经历与技能"
          note={filled.length ? `已带入 ${filled.length} 条经历，提交时一起用于对照。` : "填写这次要对照的经历，一条写一件事。"}
          action={extraFacts.length ? <Button variant="secondary" size="sm" type="button" aria-expanded={picking}
            onClick={() => setPicking((value) => !value)}>{picking ? "收起我的经历" : "从我的经历补充"}</Button> : undefined} />
        {picking ? <div className="mb-4 rounded-control bg-surface-row px-4 py-3">
          <ul className="m-0 flex list-none flex-col p-0">
            {extraFacts.map((statement) => <li key={statement} className="border-b border-line-quiet py-2 first:pt-0 last:border-b-0 last:pb-0">
              <label className={CHOICE}>
                <input className={CHOICE_INPUT} type="checkbox" checked={false} onChange={() => toggleFact(statement)} />
                <span className="min-w-0 text-12 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">{statement}</span>
              </label>
            </li>)}
          </ul>
        </div> : null}
        <div className="flex min-w-0 flex-col gap-4">
          {facts.map((fact, index) => <div className="flex min-w-0 flex-col gap-2" key={index}>
            <label className="m-0 flex min-w-0 flex-col gap-1.5 text-13 text-ink">
              <span className={LABEL}>经历 {index + 1}</span>
              <AutoGrowTextarea className={`${TEXTAREA} min-h-[92px]`} id={"diagnostic-fact-" + index} maxLength={500} value={fact} required
                placeholder="例如：在订单服务中负责…，把 P99 从 800ms 降到 220ms。"
                onChange={(event) => setFacts((items) => items.map((value, position) => position === index ? event.target.value : value))} />
            </label>
            <div><Button variant="link" size="sm" type="button" aria-label={"移除第 " + (index + 1) + " 条个人经历"} onClick={() => setFacts((items) => items.filter((_, position) => position !== index))}>移除这条</Button></div>
          </div>)}
          {!filled.length && loadState === "loading" ? <p className={HINT} role="status">正在读取已保存的经历…</p> : null}
          {filled.length < DIAGNOSTIC_FACT_LIMIT ? <div className="shrink-0"><Button variant="secondary" type="button" onClick={() => setFacts((items) => [...items, ""])}>再添加一条经历</Button></div> : null}
        </div>
      </Surface>
    </form>
    {/* 唯一的主操作原来只在页头：多加几条经历后表单变长，用户得往回滚才找得到提交。
        改成随滚动停在视口底部，并说明被禁用时还差什么。
        这条会盖住滚到它下面的表单内容，所以必须是一个看得出来的浮层：
        原来用和画布一样的底色加一条几乎看不见的线，内容经过时像被拦腰切断。 */}
    <div className="sticky bottom-0 z-10 mt-5 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-t border-line bg-paper px-6 py-4 shadow-(--shadow-dock)">
      <span className="min-w-0 text-13 leading-[1.6] text-ink-secondary" role="status">
        {blockedReason ?? `将对照 ${filled.length} 条经历。`}
      </span>
      {submitButton}
    </div>
    {loadState === "ready" && !roles.length ? <p className="m-0 mt-4 text-12 text-ink-muted">还没有保存过岗位。<Link className="text-action-text no-underline hover:underline" href="/roles">去目标岗位添加</Link>，之后分析时就不用再粘贴原文。</p> : null}
  </div>;
}
