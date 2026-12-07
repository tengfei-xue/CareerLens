"use client";

import Link from "next/link";
import { useState } from "react";
import { fetchMemory, fetchMemoryReuse, type MemoryFact, type MemoryReference } from "../../lib/memory-api";

export default function PreparationMemory({ value, disabled, onChange }: {
  value: MemoryReference[];
  disabled: boolean;
  onChange: (next: MemoryReference[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<"idle" | "loading" | "disabled" | "ready" | "error">("idle");
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [page, setPage] = useState(0);

  async function load(next: number) {
    setState("loading");
    try {
      if (!(await fetchMemoryReuse()).enabled) { setState("disabled"); return; }
      const result = await fetchMemory(next);
      setFacts(result.facts);
      setPage(result.page);
      setState("ready");
    } catch {
      setState("error");
    }
  }

  return <div className="memory-pick">
    <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-6 gap-y-2">
      <div className="min-w-0">
        <p className="m-0 text-13 font-(--weight-control) text-ink">我的经历</p>
        <p className="m-0 mt-0.5 text-12 leading-[1.55] text-ink-muted">可选。勾选已确认的背景事实，本次方案会一并参考。</p>
      </div>
      <div className="flex flex-none flex-wrap items-center gap-x-4 gap-y-1">
        {value.length > 0 ? <span className="text-12 text-ink-muted" role="status">已选 {value.length} 条</span> : null}
        {value.length > 0 ? <button type="button" className="link-action" disabled={disabled} onClick={() => onChange([])}>清除</button> : null}
        <button type="button" className="link-action" aria-expanded={open} aria-controls="preparation-memory-picker"
          disabled={disabled} onClick={() => { setOpen(!open); if (!open) void load(0); }}>
          {open ? "收起" : "选择记忆"}
        </button>
      </div>
    </div>
    <div id="preparation-memory-picker" hidden={!open}>
      {state === "loading" ? <p className="field-hint" role="status">正在读取我的经历…</p> : null}
      {state === "disabled" ? <p className="field-hint">记忆复用未开启。<Link className="link-action" href="/memory">前往我的经历设置</Link></p> : null}
      {state === "error" ? <p className="field-hint" role="alert">暂时无法读取我的经历。 <button type="button" className="link-action" onClick={() => void load(page)}>重新读取</button></p> : null}
      {state === "ready" ? <div className="memory-pick-body">
        {!facts.length ? <p className="field-hint">这一页没有我的经历。</p> : null}
        {facts.map((fact) => {
          const checked = value.some((item) => item.id === fact.id && item.revision === fact.revision);
          const available = fact.status === "active" && (!fact.expires_at || Date.parse(fact.expires_at) > Date.now());
          const replace = value.some((item) => item.id === fact.id);
          return <label className={`memory-pick-item${available ? "" : " is-unavailable"}`} key={fact.id}>
            <input type="checkbox" checked={checked} disabled={disabled || !checked && (!available || !replace && value.length >= 5)}
              onChange={(event) => {
                const rest = value.filter((item) => item.id !== fact.id);
                onChange(event.target.checked ? [...rest, { id: fact.id, revision: fact.revision }] : rest);
              }} />
            <span><span className="memory-pick-statement">{fact.statement}</span>
              {!available ? <span className="memory-pick-meta">已失效或过期</span> : null}</span>
          </label>;
        })}
        <div className="memory-pick-actions">
          <span className="tiny muted">已选 {value.length} / 5</span>
          <span className="memory-pick-pager">
            <button className="link-action" type="button" disabled={page === 0 || disabled} onClick={() => void load(page - 1)}>上一页</button>
            <button className="link-action" type="button" disabled={facts.length < 20 || disabled} onClick={() => void load(page + 1)}>下一页</button>
          </span>
        </div>
      </div> : null}
    </div>
  </div>;
}
