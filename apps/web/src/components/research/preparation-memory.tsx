"use client";

import { useState } from "react";
import { fetchMemory, fetchMemoryReuse, saveMemoryReuse, type MemoryFact, type MemoryReference } from "../../lib/memory-api";
import { memoryPagination } from "../../lib/memory-pagination";

const LINK_ACTION = "border-0 bg-none px-0 py-1 min-h-0 text-action-text text-12 font-semibold cursor-pointer hover:text-action-hover hover:underline hover:underline-offset-3 disabled:opacity-52 max-md:min-h-(--touch-min) max-md:inline-flex max-md:items-center";
const FIELD_HINT = "m-0 text-ink-muted text-12 leading-[1.55]";
const PICK_ITEM = "flex items-start gap-2 py-2 text-ink-secondary text-12 cursor-pointer [&>input]:flex-none [&>input]:w-[15px] [&>input]:h-[15px] [&>input]:mt-1 [&>input]:accent-action";

export default function PreparationMemory({ value, disabled, onChange }: {
  value: MemoryReference[];
  disabled: boolean;
  onChange: (next: MemoryReference[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<"idle" | "loading" | "disabled" | "enabling" | "ready" | "error">("idle");
  const [enableError, setEnableError] = useState(false);
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [page, setPage] = useState(0);

  async function load(next: number) {
    setState("loading");
    setEnableError(false);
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

  /* 自动带入默认关闭。原来这里只给一个跳去「我的经历」的链接，用户要离开
     当前页、打开开关、再回来重新填一遍才能选经历；开关就放在这个面板里，
     打开后直接读出经历列表。 */
  async function enable() {
    setState("enabling");
    setEnableError(false);
    try {
      const reuse = await fetchMemoryReuse();
      if (!(await saveMemoryReuse(true, reuse.revision)).enabled) { setState("disabled"); return; }
      await load(0);
    } catch {
      setState("disabled");
      setEnableError(true);
    }
  }

  return <div className="p-3 px-4 rounded-control bg-surface-row">
    <div className="flex min-w-0 items-start justify-between gap-x-4 gap-y-1">
      <p className="m-0 min-w-0 text-13 font-(--weight-control) leading-[1.6] text-ink">我的经历</p>
      <div className="flex flex-none flex-wrap items-center justify-end gap-x-4 gap-y-1">
        {value.length > 0 ? <span className="text-12 text-ink-muted" role="status">已选 {value.length} 条</span> : null}
        {value.length > 0 ? <button type="button" className={LINK_ACTION} disabled={disabled} onClick={() => onChange([])}>清除</button> : null}
        <button type="button" className={LINK_ACTION} aria-expanded={open} aria-controls="preparation-memory-picker"
          disabled={disabled} onClick={() => { setOpen(!open); if (!open) void load(0); }}>
          {open ? "收起" : "选择经历"}
        </button>
      </div>
    </div>
    <p className="m-0 mt-1 text-12 leading-[1.55] text-ink-muted">可选。最多勾选 5 条已保存的经历，本次准备会一并参考。</p>
    <div id="preparation-memory-picker" hidden={!open}>
      {state === "loading" ? <p className={FIELD_HINT} role="status">正在读取我的经历…</p> : null}
      {state === "enabling" ? <p className={FIELD_HINT} role="status">正在开启自动带入…</p> : null}
      {state === "disabled" ? <div className="mt-2">
        <p className={FIELD_HINT}>自动带入已关闭，开启后才能在这里选择要带上的经历。</p>
        <button type="button" className={LINK_ACTION} disabled={disabled} onClick={() => void enable()}>开启并显示经历</button>
        {enableError ? <p className={FIELD_HINT} role="alert">暂时无法开启，请重试。</p> : null}
      </div> : null}
      {state === "error" ? <p className={FIELD_HINT} role="alert">暂时无法读取我的经历。 <button type="button" className={LINK_ACTION} onClick={() => void load(page)}>重新读取</button></p> : null}
      {state === "ready" ? <div className="mt-3 pt-3 border-t border-line-quiet">
        {!facts.length ? <p className={FIELD_HINT}>这一页没有经历记录。</p> : null}
        {facts.map((fact) => {
          const checked = value.some((item) => item.id === fact.id && item.revision === fact.revision);
          /* 「求职方向」是从个人背景整理出来的求职意向，不是一段经历：
             它和经历混在同一列、外观又完全相同时，用户分不清自己选的到底是什么。 */
          const isTarget = fact.provenance_kind === "profile_target";
          const available = fact.status === "active" && (!fact.expires_at || Date.parse(fact.expires_at) > Date.now());
          const replace = value.some((item) => item.id === fact.id);
          return <label className={PICK_ITEM + (available && !isTarget ? "" : " cursor-not-allowed opacity-60")} key={fact.id}>
            <input type="checkbox" checked={checked} disabled={disabled || isTarget || !checked && (!available || !replace && value.length >= 5)}
              onChange={(event) => {
                const rest = value.filter((item) => item.id !== fact.id);
                onChange(event.target.checked ? [...rest, { id: fact.id, revision: fact.revision }] : rest);
              }} />
            <span><span className="block text-ink text-13 leading-[1.55] [overflow-wrap:anywhere]">{fact.statement}</span>
              {isTarget ? <span className="block mt-1 text-ink-muted text-12">这是求职方向，不是经历，不需要勾选</span>
                : !available ? <span className="block mt-1 text-ink-muted text-12">已失效或过期</span> : null}</span>
          </label>;
        })}
        {memoryPagination(page, facts.length).hidden ? null : <div className="flex items-center gap-3 flex-wrap mt-3 pt-3 border-t border-line-quiet">
          <span className="text-12 text-ink-muted">第 {page + 1} 页</span>
          <span className="inline-flex gap-2">
            {memoryPagination(page, facts.length).hasPrev ? <button className={LINK_ACTION} type="button" disabled={disabled} onClick={() => void load(page - 1)}>上一页</button> : null}
            {memoryPagination(page, facts.length).hasNext ? <button className={LINK_ACTION} type="button" disabled={disabled} onClick={() => void load(page + 1)}>下一页</button> : null}
          </span>
        </div>}
      </div> : null}
    </div>
  </div>;
}
