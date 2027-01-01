"use client";

import { useState } from "react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "./ui/shadcn/dialog";
import { cn } from "./ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, FIELD_LABEL, SAAS_INPUT } from "./ui/saas-surface";
import { previewSchedule, ScheduleApiError, validDay, type Availability, type Schedule, type SchedulePreview } from "../lib/preparation-schedule-api";
import { addDays, availabilityFor, pendingItem, preparationDateLabel } from "../lib/preparation-table";
import { practiceLine } from "../lib/practice-label";

const WEEKDAYS = [{ value: 1, label: "周一" }, { value: 2, label: "周二" }, { value: 3, label: "周三" }, { value: 4, label: "周四" }, { value: 5, label: "周五" }, { value: 6, label: "周六" }, { value: 7, label: "周日" }];

const CONFLICTS: Record<string, string> = {
  outside_preferred_days: "已有练习在偏好练习日以外",
  daily_budget_exceeded: "已有练习超出当天可用时长",
  weekly_budget_exceeded: "已有练习超出当周可用时长",
};

function PlanChanges({ preview }: { preview: SchedulePreview }) {
  const items = new Map(preview.items.map((item) => [item.id, item]));
  const oversized = preview.unscheduled.filter((item) => item.reason === "exceeds_daily_budget").length;
  const remaining = preview.unscheduled.length - oversized;
  return (
    <div className="max-h-[380px] space-y-3 overflow-y-auto pr-1 text-[13px] text-slate-700">
      {oversized ? <p className="text-amber-700">{oversized} 项超过每天可用时长，请增加每日时长或缩短单项练习。</p> : null}
      {remaining ? <p className="text-amber-700">{remaining} 项未排入，请延后目标日期或增加每周可用时长。</p> : null}
      {preview.conflicts.map(({ day, reason }) => (
        <div className="text-amber-700" key={day + reason}>{day} · {CONFLICTS[reason]}</div>
      ))}
      {!preview.changes.length ? <p>本次没有日期变更。</p> : null}
      {preview.changes.map((change) => {
        const item = items.get(change.item_id);
        if (!item) return null;
        return (
          <div key={item.id} className="flex items-center justify-between gap-3 border-b border-slate-100 py-2">
            <div className="min-w-0">
              <div className="truncate font-medium text-slate-900">{practiceLine(item)}</div>
              <div className="text-[12px] text-slate-500">{item.estimated_minutes} 分钟</div>
            </div>
            <span className="shrink-0 tabular-nums">
              {preparationDateLabel(change.previous_date, preview.today)} → {preparationDateLabel(change.proposed_date, preview.today)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export default function SchedulePlanner({ plan, busy, error, onClose, onConfirm }: {
  plan: Schedule;
  busy: boolean;
  error: string;
  onClose: () => void;
  onConfirm: (preview: SchedulePreview) => Promise<void>;
}) {
  const [availability, setAvailability] = useState(() => availabilityFor(plan));
  const [preview, setPreview] = useState<SchedulePreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState("");
  const locked = busy || loading;
  const canPlan = plan.items.some((item) => pendingItem(item) && (!item.scheduled_date ||
    (item.status === "suggested" && !item.user_override && item.origin !== "manual")));
  const { start_date: start, target_date: end, preferred_weekdays: days, daily_minutes: daily, weekly_minutes: weekly } = availability;
  const latest = validDay(start) ? addDays(start, 365) : undefined;
  const valid = days.length > 0 && latest && start >= plan.today && validDay(end) && end >= start && end <= latest &&
    Number.isInteger(weekly) && weekly >= 15 && weekly <= 3360;

  function adjust(changes: Partial<Availability>) {
    setMessage("");
    setAvailability({ ...availability, ...changes });
  }
  function adjustBudget(minutes: number, weekdays: number[]) {
    const capacity = minutes * weekdays.length;
    const weeklyBudget = weekly === daily * days.length ? capacity : Math.min(weekly, capacity);
    adjust({ daily_minutes: minutes, preferred_weekdays: weekdays, weekly_minutes: weeklyBudget });
  }
  async function generate() {
    if (!valid || locked || !canPlan) return;
    setLoading(true);
    setMessage("");
    try {
      setPreview(await previewSchedule(plan.revision, availability));
    } catch (cause) {
      setMessage(cause instanceof ScheduleApiError ? cause.message : "暂时无法生成预览，请重试。");
    } finally { setLoading(false); }
  }

  const input = cn(SAAS_INPUT, "mt-1.5 h-10 px-3 tabular-nums");
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !locked) onClose(); }}>
      <DialogContent className="max-h-[calc(100vh-48px)] max-w-[580px] gap-5 overflow-y-auto rounded-2xl p-7" showCloseButton={false}>
        <div>
          <DialogTitle className="text-[17px] text-slate-900">自动排期</DialogTitle>
          <DialogDescription>按优先级安排练习，保留已确认和手动指定的日期。</DialogDescription>
        </div>
        {message || error ? <p role="alert" className="text-sm text-rose-700">{message || error}</p> : null}
        {preview ? <PlanChanges preview={preview} /> : (
          <fieldset disabled={locked} className="m-0 space-y-4 border-0 p-0">
            {plan.availability && plan.planning_defaults ? (
              <button type="button" className={cn(BTN_GHOST, "h-9 px-3 text-[13px]")} onClick={() => adjust(availabilityFor(plan, true))}>使用偏好设置</button>
            ) : null}
            {!canPlan ? <div className="text-[13px] text-slate-500">当前没有可自动排期的练习。</div> : null}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <label className={FIELD_LABEL}>开始日期
                <input type="date" min={plan.today} className={input} value={start} onChange={({ target }) => adjust({ start_date: target.value })} />
              </label>
              <label className={FIELD_LABEL}>目标日期
                <input type="date" min={start} max={latest} className={input} value={end} onChange={({ target }) => adjust({ target_date: target.value })} />
              </label>
              <label className={FIELD_LABEL}>每天可用时长
                <select className={input} value={daily} onChange={({ target }) => adjustBudget(Number(target.value), days)}>
                  {[...new Set([15, 30, 45, 60, 90, 120, daily])].sort((a, b) => a - b).map((value) => <option key={value} value={value}>{value} 分钟</option>)}
                </select>
              </label>
              <label className={FIELD_LABEL}>每周上限（分钟）
                <input type="number" min={15} max={3360} className={input} value={weekly || ""} onChange={({ target }) => adjust({ weekly_minutes: Number(target.value) })} />
              </label>
            </div>
            <fieldset className="m-0 space-y-2 border-0 p-0">
              <legend className={FIELD_LABEL}>偏好练习日</legend>
              <div className="flex flex-wrap gap-2">
                {WEEKDAYS.map((day) => {
                  const active = days.includes(day.value);
                  const next = active ? days.filter((value) => value !== day.value) : [...days, day.value].sort();
                  return <button type="button" aria-pressed={active} key={day.value} disabled={!next.length}
                    onClick={() => adjustBudget(daily, next)} className={cn(BTN_GHOST, "h-9 px-3 text-[13px]", active && "bg-blue-50 text-blue-700")}>{day.label}</button>;
                })}
              </div>
            </fieldset>
            {!valid ? <p className="text-[13px] text-amber-700">请从今天起选择 365 天以内的日期范围，每周上限为 15 至 3360 分钟。</p> : null}
          </fieldset>
        )}
        <div className="flex items-center justify-end gap-2 border-t border-slate-100 pt-3">
          {preview ? <button type="button" className={cn(BTN_GHOST, "mr-auto")} disabled={locked} onClick={() => setPreview(null)}>返回调整</button> : null}
          <button type="button" className={BTN_GHOST} disabled={locked} onClick={onClose}>取消</button>
          <button type="button" className={BTN_PRIMARY} disabled={locked || !valid || !canPlan}
            onClick={() => preview ? void onConfirm(preview) : void generate()}>{preview ? "确认写入" : "生成排期预览"}</button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
