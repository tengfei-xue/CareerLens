"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { createDiagnostic, type DiagnosticInput } from "../../../lib/diagnostic-api";

export default function NewDiagnosticPage() {
  const router = useRouter();
  const [title, setTitle] = useState(""); const [jd, setJd] = useState(""); const [facts, setFacts] = useState([""]);
  const [error, setError] = useState(""); const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (busy) return; setBusy(true); setError("");
    const input: DiagnosticInput = { job: { job_id: crypto.randomUUID(), title: title.trim(), text: jd.trim(), origin: "user_pasted_text" },
      facts: facts.map((statement, index) => ({ fact_id: "fact-" + (index + 1), statement: statement.trim(), evidence_status: "self_reported", excerpt: null, origin: "user_entered" })) };
    try { const created = await createDiagnostic(input); router.push("/diagnostics/" + created.session_id); }
    catch { setError("诊断服务暂时不可用或输入无效。请检查材料后重试。"); setBusy(false); }
  }
  return <div className="diagnostic-page">
    <header className="page-head"><div><p className="page-eyebrow">岗位匹配诊断</p><h1 className="page-title">分析一个目标岗位</h1><p className="page-subtitle">粘贴岗位描述并填写相关经历。系统先整理岗位要求，待你审阅确认后再生成匹配分析。</p></div></header>
    <form onSubmit={submit}>
      <section className="section"><h2>目标岗位</h2>
        <div className="field"><label htmlFor="diagnostic-title">岗位名称</label><input id="diagnostic-title" maxLength={120} value={title} required onChange={e => setTitle(e.target.value)} /></div>
        <div className="field"><label htmlFor="diagnostic-jd">Job Description</label><textarea id="diagnostic-jd" maxLength={12000} value={jd} required onChange={e => setJd(e.target.value)} /></div>
      </section>
      <section className="section"><h2>个人经历与技能</h2><p className="section-intro">每条填写一项经历、项目或学习内容。系统会区分实际实践与学习接触。</p>
        {facts.map((fact, i) => <div className="field" key={i}><label htmlFor={"diagnostic-fact-" + i}>个人事实 {i + 1}</label><textarea id={"diagnostic-fact-" + i} className="is-compact" maxLength={500} value={fact} required onChange={e => setFacts(items => items.map((v, n) => n === i ? e.target.value : v))} />
          {facts.length > 1 && <button className="btn btn-danger" type="button" onClick={() => setFacts(items => items.filter((_, n) => n !== i))}>移除</button>}</div>)}
        {facts.length < 12 && <button className="btn btn-secondary" type="button" onClick={() => setFacts(items => [...items, ""])}>添加事实</button>}
      </section>
      {error && <p className="notice" role="alert">{error}</p>}
      <div className="row"><button className="btn btn-primary" disabled={busy || !title.trim() || !jd.trim() || facts.some(f => !f.trim())}>{busy ? "正在抽取要求…" : "提交并抽取要求"}</button></div>
    </form>
  </div>;
}
