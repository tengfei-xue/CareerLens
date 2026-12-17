"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { fetchMemory, selectMemory, type MemoryFact } from "../../lib/memory-api";
import { memoryPagination } from "../../lib/memory-pagination";
import { readableError } from "../../lib/readable-error";
import type { ProfileFact } from "../../lib/research-api";
import Icon from "../ui/icon";
import { Button } from "../ui/shadcn";

const LINK_ACTION = "border-0 bg-none px-0 py-1 min-h-0 text-action-text text-12 font-semibold cursor-pointer hover:text-action-hover hover:underline hover:underline-offset-3 disabled:opacity-52 max-md:min-h-(--touch-min) max-md:inline-flex max-md:items-center";
const PICK_ITEM = "flex items-start gap-2 py-2 text-ink-secondary text-12 cursor-pointer [&>input]:flex-none [&>input]:w-[15px] [&>input]:h-[15px] [&>input]:mt-1 [&>input]:accent-action";

export default function MemoryPicker({ onCopy, onBusyChange }: {
  onCopy: (facts: ProfileFact[]) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [page, setPage] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const lock = useRef(false);
  const copy = useRef(onCopy);
  copy.current = onCopy; // Use latest manual inputs after an asynchronous request.

  async function perform(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    onBusyChange(true);
    setBusy(true);
    setNotice(null);
    try {
      await action();
    } catch (error) {
      setNotice(`${readableError(error, "背景资料暂不可用。")} 手工输入仍然保留，可以直接生成计划。`);
    } finally {
      lock.current = false;
      onBusyChange(false);
      setBusy(false);
    }
  }

  async function load(next: number) {
    await perform(async () => {
      const result = await fetchMemory(next);
      setFacts(result.facts);
      setSelected([]);
      setPage(next);
      setLoaded(true);
    });
  }

  const available = (fact: MemoryFact) => fact.status === "active" && (!fact.expires_at || Date.parse(fact.expires_at) > Date.now());

  return (
    <div className="p-3 px-4 rounded-control bg-surface-row">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <p className="m-0 text-ink-muted text-12 leading-[1.55] flex-1 min-w-[220px]">已经保存过背景资料？可以选择最多 5 条复制到这里，复制后仍可编辑。</p>
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={() => void load(0)}>
            {loaded ? "重新加载可选资料" : "加载可选背景资料"}
          </Button>
        <Link className={LINK_ACTION} href="/memory">管理我的经历</Link>
        </div>
      </div>

      {loaded ? (
        <div className="mt-3 pt-3 border-t border-line-quiet">
          {!facts.length ? <p className="py-2 px-0 text-ink-muted text-12 leading-[1.6]">这一页没有可选资料；可以继续手工填写。</p> : null}
          {facts.map((fact) => {
            const usable = available(fact);
            return (
              <label key={fact.id} className={PICK_ITEM + (usable ? "" : " cursor-not-allowed opacity-60")}>
                <input
                  type="checkbox"
                  checked={selected.includes(fact.id)}
                  disabled={!usable || (!selected.includes(fact.id) && selected.length >= 5)}
                  onChange={(event) => setSelected((values) => event.target.checked ? [...values, fact.id] : values.filter((id) => id !== fact.id))}
                />
                <span>
                  <span className="block text-ink text-13 leading-[1.55] [overflow-wrap:anywhere]">{fact.statement}</span>
                  <span className="block mt-1 text-ink-muted text-12">
                    {fact.evidence_status === "self_reported" ? "个人自述" : "证据不足"}
                    {usable ? "" : " · 已失效或过期"}
                  </span>
                </span>
              </label>
            );
          })}
          <div className="flex items-center gap-3 flex-wrap mt-3 pt-3 border-t border-line-quiet">
            <Button
              size="sm"
              type="button"
              disabled={!selected.length || busy}
              onClick={() => void perform(async () => {
                const references = facts.filter((fact) => selected.includes(fact.id)).map(({ id, revision }) => ({ id, revision }));
                const profile = await selectMemory(references);
                copy.current(profile);
                setSelected([]);
                setNotice("已复制为本次普通事实。请核对后生成并审阅计划；尚未启动研究。");
              })}
            >
              复制所选事实到本次输入
            </Button>
            <span className="text-12 text-ink-muted">已选 {selected.length} / 5</span>
            {memoryPagination(page, facts.length).hidden ? null : <span className="inline-flex items-center gap-2">
              <span className="text-12 text-ink-muted">第 {page + 1} 页</span>
              {memoryPagination(page, facts.length).hasPrev ? <button className={LINK_ACTION} type="button" disabled={busy} onClick={() => void load(page - 1)}>上一页</button> : null}
              {memoryPagination(page, facts.length).hasNext ? <button className={LINK_ACTION} type="button" disabled={busy} onClick={() => void load(page + 1)}>下一页</button> : null}
            </span>}
          </div>
        </div>
      ) : null}

      {notice ? (
        <p className="flex items-start gap-1 mt-3 text-ink-secondary text-12 leading-[1.55]" role="status">
          <Icon name="info" size={13} />{notice}
        </p>
      ) : null}
    </div>
  );
}
