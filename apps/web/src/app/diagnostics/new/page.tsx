"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Button } from "../../../components/ui/shadcn/button";
import PageHeader, { Surface, SurfaceHead } from "../../../components/ui/page-header";
import { ErrorNotice } from "../../../components/ui/states";
import { createDiagnostic, type DiagnosticInput } from "../../../lib/diagnostic-api";

const FIELD = "m-0 grid content-start gap-1.5 text-13 text-ink";
const LABEL = "font-(--weight-control) text-ink";
const HINT = "text-12 leading-[1.5] text-ink-muted";
const INPUT = "h-(--control-h) w-full rounded-control border border-line-strong bg-paper px-3 text-14 text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/35";
const TEXTAREA = "min-h-[120px] w-full resize-y rounded-control border border-line-strong bg-paper px-3 py-2.5 text-14 leading-[1.65] text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/35";

export default function NewDiagnosticPage() {
  const router = useRouter();
  const [title, setTitle] = useState(""); const [jd, setJd] = useState(""); const [facts, setFacts] = useState([""]);
  const [error, setError] = useState(""); const [busy, setBusy] = useState(false);
  const ready = !busy && !!title.trim() && !!jd.trim() && facts.every(f => f.trim());
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (busy || !ready) return; setBusy(true); setError("");
    const input: DiagnosticInput = { job: { job_id: crypto.randomUUID(), title: title.trim(), text: jd.trim(), origin: "user_pasted_text" },
      facts: facts.map((statement, index) => ({ fact_id: "fact-" + (index + 1), statement: statement.trim(), evidence_status: "self_reported", excerpt: null, origin: "user_entered" })) };
    try { const created = await createDiagnostic(input); router.push("/diagnostics/" + created.session_id); }
    catch { setError("诊断服务暂时不可用或输入无效。请检查材料后重试。"); setBusy(false); }
  }
  const submitButton = <Button type="submit" form="diagnostic-new-form" disabled={!ready}>{busy ? "正在抽取要求…" : "提交并抽取要求"}</Button>;
  return <div className="flex min-w-0 flex-1 flex-col *:min-w-0">
    <PageHeader title="分析一个目标岗位" subtitle="粘贴岗位描述并填写相关经历。系统先整理岗位要求，待你审阅确认后再生成匹配分析。" actions={submitButton} />
    {error && <ErrorNotice>{error}</ErrorNotice>}
    <form id="diagnostic-new-form" className="grid min-w-0 flex-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,460px)]" onSubmit={submit}>
      <Surface labelledBy="diagnostic-job-heading" className="flex flex-1 flex-col">
        <SurfaceHead id="diagnostic-job-heading" title="目标岗位" note="岗位名称用于区分记录，描述会被拆成一条条可核对的要求。" />
        <div className="grid flex-1 content-start gap-4 py-4">
          <label className={FIELD}>
            <span className={LABEL}>岗位名称</span>
            <input className={INPUT} id="diagnostic-title" maxLength={120} value={title} required placeholder="例如：Java 后端工程师 · 某公司" onChange={e => setTitle(e.target.value)} />
          </label>
          <label className={FIELD}>
            <span className={LABEL}>岗位描述</span>
            <textarea className={`${TEXTAREA} min-h-[260px]`} id="diagnostic-jd" maxLength={12000} value={jd} required placeholder="粘贴完整的招聘要求原文" onChange={e => setJd(e.target.value)} />
            <span className={HINT}>原文越完整，拆分出的要求越准确。</span>
          </label>
        </div>
      </Surface>
      <Surface labelledBy="diagnostic-facts-heading" className="flex flex-1 flex-col">
        <SurfaceHead id="diagnostic-facts-heading" title="个人经历与技能" note="一条写一项经历、项目或学习内容，系统会区分实际实践与学习接触。" />
        <div className="flex min-w-0 flex-1 flex-col gap-4 py-4">
          {facts.map((fact, i) => <div className="flex min-w-0 flex-1 flex-col gap-2" key={i}>
            <label className="m-0 flex min-w-0 flex-1 flex-col gap-1.5 text-13 text-ink">
              <span className={LABEL}>经历 {i + 1}</span>
              <textarea className={`${TEXTAREA} min-h-[84px] flex-1`} id={"diagnostic-fact-" + i} maxLength={500} value={fact} required placeholder="例如：在订单服务中负责…，把 P99 从 800ms 降到 220ms。" onChange={e => setFacts(items => items.map((v, n) => n === i ? e.target.value : v))} />
            </label>
            {facts.length > 1 ? <div><Button variant="quiet" size="sm" type="button" aria-label={"移除第 " + (i + 1) + " 条个人事实"} onClick={() => setFacts(items => items.filter((_, n) => n !== i))}>移除这条</Button></div> : null}
          </div>)}
          {facts.length < 12 ? <div className="shrink-0"><Button variant="secondary" type="button" onClick={() => setFacts(items => [...items, ""])}>再添加一条经历</Button></div> : null}
        </div>
      </Surface>
    </form>
  </div>;
}
