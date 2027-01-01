"use client";

import { useRef, useState } from "react";
import {
  correctMemory, memoryContentError, memoryDraftSaveHint, MemoryApiError, saveMemory,
  type MemoryContent, type MemoryFact,
} from "../../lib/memory-api";
import { Dialog, DialogContent, DialogTitle } from "../ui/shadcn/dialog";
import { BTN_GHOST, BTN_PRIMARY, FIELD_LABEL, SAAS_INPUT } from "../ui/saas-surface";

function localTime(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export default function MemoryEditor({ original, onClose, onSaved }: {
  original: MemoryFact | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [statement, setStatement] = useState(original?.statement ?? "");
  const [excerpt, setExcerpt] = useState(original?.excerpt ?? "");
  const [evidence, setEvidence] = useState<MemoryContent["evidence_status"]>(original?.evidence_status ?? "self_reported");
  const [expiry, setExpiry] = useState(localTime(original?.expires_at));
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestId = useRef<string | null>(null);
  const sending = useRef(false);
  const sameExpiry = expiry === localTime(original?.expires_at);
  const draft = { statement: statement.trim(), excerpt: excerpt.trim() || null, evidence_status: evidence };
  const unchanged = sameExpiry && original?.status === "active" ? memoryDraftSaveHint(original, draft) : "";

  async function save() {
    if (sending.current || !confirmed || unchanged) return;
    const content: MemoryContent = {
      ...draft, confirmed: true,
      expires_at: sameExpiry ? original?.expires_at ?? null : expiry ? new Date(expiry).toISOString() : null,
    };
    const problem = memoryContentError(content);
    if (problem) { setError(problem); return; }
    sending.current = true;
    setBusy(true);
    try {
      if (original) await correctMemory(original, content);
      else {
        requestId.current ??= crypto.randomUUID();
        await saveMemory(requestId.current, content);
      }
      onSaved();
    } catch (cause) {
      setError(cause instanceof MemoryApiError ? cause.message : "未能确认保存结果，请重试或重新读取列表。");
    } finally { sending.current = false; setBusy(false); }
  }

  return <Dialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
    <DialogContent className="max-h-[90dvh] overflow-y-auto rounded-2xl p-6" showCloseButton={!busy} aria-describedby={undefined}>
      <DialogTitle>{original ? "修改经历" : "添加经历"}</DialogTitle>
      <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
        <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0">
          <div className="grid gap-4" onChange={() => { setError(""); setConfirmed(false); }}>
            <label className={FIELD_LABEL}>经历内容
              <textarea id="memory-statement" className={`${SAAS_INPUT} mt-1.5 min-h-24 p-3`} required rows={3}
                value={statement} onChange={(e) => setStatement(e.target.value)} placeholder="写下你做过的事、负责的部分和结果" />
            </label>
            <label className={FIELD_LABEL}>原文片段（选填）
              <textarea className={`${SAAS_INPUT} mt-1.5 p-3`} rows={2} value={excerpt}
                onChange={(e) => setExcerpt(e.target.value)} placeholder="原文需包含上面的完整经历" />
            </label>
            <div className="grid gap-3 sm:grid-cols-[1fr_1.4fr]">
              <label className={FIELD_LABEL}>依据
                <select className={`${SAAS_INPUT} mt-1.5 h-10 px-2`} value={evidence}
                  onChange={(event) => setEvidence(event.target.value === "insufficient" ? "insufficient" : "self_reported")}>
                  <option value="self_reported">本人自述</option><option value="insufficient">依据不足</option>
                </select>
              </label>
              <label className={FIELD_LABEL}>有效期（本机时间，选填）
                <input type="datetime-local" className={`${SAAS_INPUT} mt-1.5 h-10 px-2`} value={expiry} onChange={(e) => setExpiry(e.target.value)} />
              </label>
            </div>
          </div>
          <label className="flex items-center gap-2 text-[13px] text-slate-700">
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
            {original?.status === "invalidated" ? "确认内容准确，恢复这条经历" : "确认内容准确，保存到我的经历"}
          </label>
          {error ? <p className="m-0 text-[13px] text-red-700" role="alert">{error}</p>
            : unchanged && confirmed ? <p role="status" className="m-0 text-[13px] text-slate-600">{unchanged}</p> : null}
          <div className="flex justify-end gap-2">
            <button type="button" className={BTN_GHOST} onClick={onClose}>取消</button>
            <button type="submit" className={BTN_PRIMARY} disabled={!confirmed || !draft.statement || !!unchanged}>
              {busy ? "正在保存…" : original ? "保存修改" : "保存经历"}
            </button>
          </div>
        </fieldset>
      </form>
    </DialogContent>
  </Dialog>;
}
