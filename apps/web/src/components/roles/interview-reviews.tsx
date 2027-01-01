"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ChevronDown, Plus } from "lucide-react";
import { RoleApiError } from "../../lib/roles-api";
import { deleteReview, fetchReviews, outcomes, rejectionReasons, practiceFromReview, saveReview, type Review } from "../../lib/role-progress-api";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";
import { Dialog, DialogContent, DialogTitle } from "../ui/shadcn/dialog";
import { useConfirm } from "../ui/use-confirm";

const secondary = cn(BTN_GHOST, "h-8 px-3 text-[12px] font-medium");
const field = cn(SAAS_INPUT, "mt-1 min-w-0 px-2.5 py-2");

function newReview(): Review {
  const today = new Date();
  const localDate = new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  return { id: crypto.randomUUID(), revision: 0, interview_date: localDate, round_name: "", outcome: "pending", notes: "", next_practice: "" };
}

function failure(cause: unknown) {
  if (cause instanceof RoleApiError) {
    if (cause.code === "SCHEDULE_ITEM_LIMIT") return "每日安排已达容量上限。";
    if (cause.code === "SCHEDULE_ITEM_EXISTS") return "这项练习已关联其他岗位，请到每日安排核对。";
    if (cause.status === 409 || cause.status === 404) return "岗位或复盘已变更，请重新读取后核对。";
    if (cause.status === 422) return "请检查面试日期、轮次和内容长度。";
  }
  return "无法确认操作结果，请检查连接后重试。";
}

function ReviewEditor({ roleId, original, onClose }: { roleId: string; original: Review; onClose: (saved: boolean) => void }) {
  const [draft, setDraft] = useState(original);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const { confirm, dialog } = useConfirm();
  const dirty = JSON.stringify(draft) !== JSON.stringify(original);

  useEffect(() => {
    if (!dirty) return;
    const preventLoss = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", preventLoss);
    return () => window.removeEventListener("beforeunload", preventLoss);
  }, [dirty]);

  async function close() {
    if (saving) return;
    if (dirty && !await confirm({ title: "放弃未保存的复盘？", confirmLabel: "放弃修改", cancelLabel: "继续编辑", danger: true })) return;
    onClose(false);
  }

  async function submit() {
    if (saving || !draft.round_name.trim()) return;
    setSaving(true);
    setError("");
    try {
      await saveReview(roleId, draft);
      onClose(true);
    } catch (cause) {
      setError(failure(cause));
      setSaving(false);
    }
  }

  return <>
    <Dialog open onOpenChange={(open) => { if (!open) void close(); }}>
      <DialogContent aria-describedby={undefined} className="max-h-[90dvh] overflow-y-auto">
        <DialogTitle>{draft.revision ? "编辑面试复盘" : "新增面试复盘"}</DialogTitle>
        <form onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <fieldset disabled={saving} className="m-0 grid min-w-0 gap-4 border-0 p-0 text-[13px] text-slate-700">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label>面试日期<input className={field} type="date" required value={draft.interview_date} onChange={(e) => setDraft({ ...draft, interview_date: e.target.value })} /></label>
              <label>面试结果<select className={field} value={draft.outcome} onChange={(e) => setDraft({ ...draft, outcome: e.target.value as Review["outcome"], rejection_reason: null })}>
                {Object.entries(outcomes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select></label>
            </div>
            {draft.outcome === "rejected" ? <label>未通过原因（选填）
              <select className={field} value={draft.rejection_reason ?? ""} onChange={(e) => setDraft({ ...draft, rejection_reason: (e.target.value || null) as Review["rejection_reason"] })}>
                <option value="">未说明</option>
                {Object.entries(rejectionReasons).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </label> : null}
            <label>面试轮次<input className={field} required maxLength={60} placeholder="例如，技术一面" value={draft.round_name} onChange={(e) => setDraft({ ...draft, round_name: e.target.value })} /></label>
            <label>复盘笔记<textarea className={field} rows={5} maxLength={4000} value={draft.notes} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} /></label>
            <label>下一项练习<input className={field} maxLength={240} value={draft.next_practice} onChange={(e) => setDraft({ ...draft, next_practice: e.target.value })} /></label>
            {error ? <div role="alert" className="text-red-700">{error}</div> : null}
            <div className="flex justify-end gap-2">
              <button className={secondary} type="button" onClick={() => void close()}>取消</button>
              <button className={cn(BTN_PRIMARY, "h-8 px-3")} type="submit" disabled={!dirty || !draft.round_name.trim()}>{saving ? "保存中…" : "保存复盘"}</button>
            </div>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
    {dialog}
  </>;
}

export default function InterviewReviews({ roleId, applied, onChanged }: { roleId: string; applied: boolean; onChanged: () => void }) {
  const [expanded, setExpanded] = useState<boolean | null>(null);
  const open = expanded ?? applied;
  const [editor, setEditor] = useState<Review | null>(null);
  const [page, setPage] = useState(0);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState<Awaited<ReturnType<typeof fetchReviews>> | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  useEffect(() => {
    if (!open) return;
    let active = true;
    setData(null);
    setError("");
    void fetchReviews(roleId, page * 20).then((value) => {
      if (!active) return;
      if (!value.items.length && page > 0) setPage(page - 1);
      else setData(value);
    }).catch(() => { if (active) setError("面试复盘读取失败。"); });
    return () => { active = false; };
  }, [open, roleId, page, retry]);

  async function act(item: Review, action: "delete" | "practice") {
    if (busy) return;
    if (action === "delete" && !await confirm({ title: "删除「" + item.round_name + "」复盘？", description: "删除后无法恢复，已加入每日安排的练习会保留。", confirmLabel: "删除复盘", danger: true })) return;
    setBusy(true);
    setError("");
    try {
      if (action === "delete") {
        await deleteReview(roleId, item);
        setRetry((value) => value + 1);
      } else {
        await practiceFromReview(roleId, item);
        setData((previous) => previous && ({
          ...previous,
          items: previous.items.map((row) => row.review.id === item.id ? { ...row, added: true } : row),
        }));
      }
      onChanged();
    } catch (cause) { setError(failure(cause)); }
    finally { setBusy(false); }
  }

  return <section className="min-w-0 border-y border-slate-200 py-3 text-[13px] text-slate-700">
    <div className="flex items-center justify-between gap-2">
      <button type="button" aria-expanded={open} onClick={() => setExpanded(!open)} className="flex items-center gap-1 font-semibold text-slate-900">
        面试复盘<ChevronDown aria-hidden className={cn("size-4", open && "rotate-180")} />
      </button>
      <button type="button" className={secondary} disabled={busy} onClick={() => { setExpanded(true); setEditor(newReview()); }}><Plus aria-hidden className="size-3.5" />新增复盘</button>
    </div>
    {open ? <div className="mt-2 divide-y divide-slate-100">
      {error ? <div role="alert" className="text-red-700">{error} <button type="button" onClick={() => setRetry((value) => value + 1)}>重新读取</button></div> : null}
      {!data && !error ? <span role="status">正在读取…</span> : null}
      {data?.items.length === 0 ? <span className="text-[12px] text-slate-500">暂无复盘</span> : null}
      {data?.items.map(({ review: item, added }) => <article key={item.id} className="space-y-2 py-3 wrap-anywhere">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <strong>{item.round_name}</strong><time className="text-slate-500 tabular-nums">{item.interview_date}</time><span className="ml-auto text-[12px]">{outcomes[item.outcome]}{item.rejection_reason && " · " + rejectionReasons[item.rejection_reason]}</span>
        </div>
        {item.notes ? <p className="m-0 whitespace-pre-wrap leading-relaxed">{item.notes}</p> : null}
        {item.next_practice ? <p className="m-0 mt-2 rounded-lg bg-slate-50 p-2"><span className="mr-2 text-slate-500">下一项练习</span>{item.next_practice}</p> : null}
        <div className="flex flex-wrap items-center gap-3 text-[12px]">
          {item.next_practice && (added
            ? <Link className="text-[#0066ff]" href={"/preparation?roleId=" + encodeURIComponent(roleId)}>查看每日安排</Link>
            : <button type="button" className={secondary} disabled={busy} onClick={() => void act(item, "practice")}>加入每日安排</button>)}
          <button type="button" className="ml-auto" disabled={busy} onClick={() => setEditor(item)}>编辑复盘</button>
          <button type="button" className="text-red-700" disabled={busy} onClick={() => void act(item, "delete")}>删除复盘</button>
        </div>
      </article>)}
      {data && (page > 0 || data.hasMore) ? <div className="flex justify-end gap-2 pt-2">
        <button className={secondary} disabled={busy || !page} onClick={() => setPage(page - 1)}>上一页</button>
        <button className={secondary} disabled={busy || !data.hasMore} onClick={() => setPage(page + 1)}>下一页</button>
      </div> : null}
    </div> : null}
    {editor ? <ReviewEditor original={editor} roleId={roleId} onClose={(saved) => {
      setEditor(null);
      if (saved) { onChanged(); setPage(0); setRetry((value) => value + 1); }
    }} /> : null}
    {dialog}
  </section>;
}
