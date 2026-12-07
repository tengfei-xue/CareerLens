"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { fetchMemory, selectMemory, type MemoryFact } from "../../lib/memory-api";
import type { ProfileFact } from "../../lib/research-api";
import Icon from "../ui/icon";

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
      const detail = error instanceof TypeError || (error instanceof DOMException && error.name === "AbortError") || !(error instanceof Error)
        ? "背景资料暂不可用。"
        : error.message;
      setNotice(`${detail} 手工输入仍然保留，可以直接生成计划。`);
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
    <div className="memory-pick">
      <div className="memory-pick-head">
        <p className="field-hint">已经保存过背景资料？可以选择最多 5 条复制到这里，复制后仍可编辑。</p>
        <div className="row">
          <button className="btn btn-secondary btn-sm" type="button" disabled={busy} onClick={() => void load(0)}>
            {loaded ? "重新加载可选资料" : "加载可选背景资料"}
          </button>
          <Link className="link-action" href="/memory">管理我的经历</Link>
        </div>
      </div>

      {loaded ? (
        <div className="memory-pick-body">
          {!facts.length ? <p className="panel-empty">这一页没有可选资料；可以继续手工填写。</p> : null}
          {facts.map((fact) => {
            const usable = available(fact);
            return (
              <label key={fact.id} className={`memory-pick-item${usable ? "" : " is-unavailable"}`}>
                <input
                  type="checkbox"
                  checked={selected.includes(fact.id)}
                  disabled={!usable || (!selected.includes(fact.id) && selected.length >= 5)}
                  onChange={(event) => setSelected((values) => event.target.checked ? [...values, fact.id] : values.filter((id) => id !== fact.id))}
                />
                <span>
                  <span className="memory-pick-statement">{fact.statement}</span>
                  <span className="memory-pick-meta">
                    {fact.evidence_status === "self_reported" ? "个人自述" : "证据不足"} · 用户显式确认 · 版本 {fact.revision}
                    {usable ? "" : " · 已失效或过期"}
                  </span>
                </span>
              </label>
            );
          })}
          <div className="memory-pick-actions">
            <button
              className="btn btn-primary btn-sm"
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
            </button>
            <span className="tiny muted">已选 {selected.length} / 5</span>
            <span className="memory-pick-pager">
              <button className="link-action" type="button" disabled={page === 0 || busy} onClick={() => void load(page - 1)}>上一页</button>
              <button className="link-action" type="button" disabled={facts.length < 20 || busy} onClick={() => void load(page + 1)}>下一页</button>
            </span>
          </div>
        </div>
      ) : null}

      {notice ? (
        <p className="memory-pick-notice" role="status">
          <Icon name="info" size={13} />{notice}
        </p>
      ) : null}
    </div>
  );
}
