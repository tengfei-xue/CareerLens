"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Button } from "../../../components/ui/shadcn/button";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import { ErrorNotice } from "../../../components/ui/states";
import { createDiagnostic, type DiagnosticInput } from "../../../lib/diagnostic-api";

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
  return <div className="min-w-0 *:min-w-0">
    <PageHeader title="分析一个目标岗位" subtitle="粘贴岗位描述并填写相关经历。系统先整理岗位要求，待你审阅确认后再生成匹配分析。" actions={submitButton} />
    {error && <ErrorNotice>{error}</ErrorNotice>}
    <form id="diagnostic-new-form" className="grid gap-4 min-w-0" onSubmit={submit}>
      <Panel title="目标岗位">
        <div className="field"><label htmlFor="diagnostic-title">岗位名称</label><input id="diagnostic-title" maxLength={120} value={title} required onChange={e => setTitle(e.target.value)} /></div>
        <div className="field"><label htmlFor="diagnostic-jd">Job Description</label><textarea id="diagnostic-jd" maxLength={12000} value={jd} required onChange={e => setJd(e.target.value)} /></div>
      </Panel>
      <Panel title="个人经历与技能" caption="每条填写一项经历、项目或学习内容。系统会区分实际实践与学习接触。">
        <div className="grid gap-3 min-w-0">
          {facts.map((fact, i) => <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-3 items-start max-md:grid-cols-[minmax(0,1fr)]" key={i}>
            <div className="field"><label htmlFor={"diagnostic-fact-" + i}>个人事实 {i + 1}</label><textarea id={"diagnostic-fact-" + i} className="is-compact" maxLength={500} value={fact} required onChange={e => setFacts(items => items.map((v, n) => n === i ? e.target.value : v))} /></div>
            {facts.length > 1 ? <div className="mt-2"><Button variant="destructive" size="sm" type="button" aria-label={"移除第 " + (i + 1) + " 条个人事实"} onClick={() => setFacts(items => items.filter((_, n) => n !== i))}>移除</Button></div> : null}
          </div>)}
        </div>
        {facts.length < 12 && <div className="row"><Button variant="secondary" type="button" onClick={() => setFacts(items => [...items, ""])}>添加事实</Button></div>}
      </Panel>
    </form>
  </div>;
}
