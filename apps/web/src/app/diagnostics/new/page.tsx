"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Button } from "../../../components/ui/shadcn/button";
import PageHeader, { Surface, SurfaceHead } from "../../../components/ui/page-header";
import { ErrorNotice } from "../../../components/ui/states";
import { createDiagnostic, type DiagnosticInput } from "../../../lib/diagnostic-api";
import { fetchMemory, type MemoryFact } from "../../../lib/memory-api";

const FIELD = "m-0 grid content-start gap-1.5 text-13 text-ink";
const LABEL = "font-(--weight-control) text-ink";
const HINT = "text-12 leading-[1.5] text-ink-muted";
const INPUT = "h-(--control-h) w-full rounded-control border border-line-strong bg-paper px-3 text-14 text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/35";
const TEXTAREA = "min-h-[120px] w-full resize-y rounded-control border border-line-strong bg-paper px-3 py-2.5 text-14 leading-[1.65] text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/35";

export default function NewDiagnosticPage() {
  const router = useRouter();
  const [title, setTitle] = useState(""); const [jd, setJd] = useState(""); const [facts, setFacts] = useState([""]);
  const [error, setError] = useState(""); const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<MemoryFact[]>([]);
  const [savedState, setSavedState] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [picking, setPicking] = useState(false);
  const [added, setAdded] = useState<string[]>([]);
  function loadSaved() {
    if (savedState !== "idle") return;
    setSavedState("loading");
    fetchMemory(0).then(result => {
      setSaved(result.facts.filter(fact => fact.status === "active" && fact.provenance_kind !== "profile_target" && (!fact.expires_at || Date.parse(fact.expires_at) > Date.now())));
      setSavedState("ready");
    }).catch(() => setSavedState("error"));
  }
  function addSaved(fact: MemoryFact) {
    if (added.includes(fact.id) || facts.filter(item => item.trim()).length >= 12) return;
    setFacts(items => [...items.filter(item => item.trim()), fact.statement]);
    setAdded(ids => [...ids, fact.id]);
  }
  const ready = !busy && !!title.trim() && !!jd.trim() && facts.every(f => f.trim());
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (busy || !ready) return; setBusy(true); setError("");
    const input: DiagnosticInput = { job: { job_id: crypto.randomUUID(), title: title.trim(), text: jd.trim(), origin: "user_pasted_text" },
      facts: facts.map((statement, index) => ({ fact_id: "fact-" + (index + 1), statement: statement.trim(), evidence_status: "self_reported", excerpt: null, origin: "user_entered" })) };
    try { const created = await createDiagnostic(input); router.push("/diagnostics/" + created.session_id); }
    catch { setError("岗位分析服务暂时不可用或输入无效。请检查材料后重试。"); setBusy(false); }
  }
  const submitButton = <Button type="submit" form="diagnostic-new-form" disabled={!ready}>{busy ? "正在抽取要求…" : "提交并抽取要求"}</Button>;
  return <div className="flex min-w-0 flex-1 flex-col *:min-w-0">
    <PageHeader title="分析一个目标岗位" actions={submitButton} />
    {error && <ErrorNotice>{error}</ErrorNotice>}
    <form id="diagnostic-new-form" className="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,420px)]" onSubmit={submit}>
      <Surface labelledBy="diagnostic-job-heading" className="flex flex-col">
        <SurfaceHead id="diagnostic-job-heading" title="岗位信息" />
        <div className="flex min-w-0 flex-1 flex-col gap-4 py-4">
          <label className={FIELD}>
            <span className={LABEL}>岗位名称</span>
            <input className={INPUT} id="diagnostic-title" maxLength={120} value={title} required placeholder="例如：Java 后端工程师 · 某公司" onChange={e => setTitle(e.target.value)} />
          </label>
          <label className={FIELD}>
            <span className={LABEL}>岗位描述</span>
            <textarea className={`${TEXTAREA} min-h-[300px] flex-1`} id="diagnostic-jd" maxLength={12000} value={jd} required placeholder="粘贴完整的招聘要求原文" onChange={e => setJd(e.target.value)} />
          </label>
        </div>
      </Surface>
      <Surface labelledBy="diagnostic-facts-heading" className="flex flex-col">
        <SurfaceHead id="diagnostic-facts-heading" title="个人经历与技能"
          action={<Button variant="secondary" size="sm" type="button" aria-expanded={picking} onClick={() => { setPicking(value => !value); loadSaved(); }}>{picking ? "收起我的经历" : "从我的经历选择"}</Button>} />
        {picking ? <div className="rounded-control bg-surface-row px-4 py-3">
          {savedState === "loading" ? <p className="m-0 text-12 text-ink-muted" role="status">正在读取我的经历…</p> : null}
          {savedState === "error" ? <p className="m-0 text-12 text-ink-muted" role="status">我的经历暂时读不到，可以在下方直接填写。</p> : null}
          {savedState === "ready" && !saved.length ? <p className="m-0 text-12 text-ink-muted">我的经历里还没有可用经历。</p> : null}
          {savedState === "ready" && saved.length ? <ul className="m-0 flex list-none flex-col p-0">
            {saved.map(fact => {
              const used = added.includes(fact.id);
              return <li className="flex items-start justify-between gap-3 border-b border-line-quiet py-2 first:pt-0 last:border-b-0 last:pb-0" key={fact.id}>
                <span className="min-w-0 text-12 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]">{fact.statement}</span>
                <Button variant="quiet" size="sm" type="button" className="shrink-0" disabled={used} onClick={() => addSaved(fact)}>{used ? "已添加" : "添加"}</Button>
              </li>;
            })}
          </ul> : null}
        </div> : null}
        <div className="flex min-w-0 flex-col gap-4 py-4">
          {facts.map((fact, i) => <div className="flex min-w-0 flex-col gap-2" key={i}>
            <label className="m-0 flex min-w-0 flex-col gap-1.5 text-13 text-ink">
              <span className={LABEL}>经历 {i + 1}</span>
              <textarea className={`${TEXTAREA} min-h-[92px]`} id={"diagnostic-fact-" + i} maxLength={500} value={fact} required placeholder="例如：在订单服务中负责…，把 P99 从 800ms 降到 220ms。" onChange={e => setFacts(items => items.map((v, n) => n === i ? e.target.value : v))} />
            </label>
            {facts.length > 1 ? <div><Button variant="quiet" size="sm" type="button" aria-label={"移除第 " + (i + 1) + " 条个人事实"} onClick={() => setFacts(items => items.filter((_, n) => n !== i))}>移除这条</Button></div> : null}
          </div>)}
          {facts.length < 12 ? <div className="shrink-0 pt-1"><Button variant="secondary" type="button" onClick={() => setFacts(items => [...items, ""])}>再添加一条经历</Button></div> : null}
        </div>
      </Surface>
    </form>
  </div>;
}
