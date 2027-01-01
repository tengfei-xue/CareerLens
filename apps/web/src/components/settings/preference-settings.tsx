"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, Loader2 } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { useUnsavedGuard } from "./unsaved-guard";
import {
  DEFAULT_PREPARATION,
  DAILY_MINUTES,
  FEEDBACK_TONES,
  fetchPreferences,
  PreferencesApiError,
  savePreferences,
  type DailyMinutes,
  type FeedbackTone,
  type Preferences,
  type PreparationPreferences,
} from "../../lib/preferences-api";
import { useSettingsToast } from "./settings-toast";
import { SaveButton, Toggle, CARD, BTN_SECONDARY, HINT, HAIRLINE, DIVIDE, INPUT } from "./settings-controls";

const CHIP = "inline-flex h-8 cursor-pointer items-center rounded-full border border-slate-900/[0.1] bg-white px-3.5 text-[12.5px] font-medium text-slate-600 transition-colors duration-[130ms] hover:border-slate-900/[0.22] hover:text-slate-900 disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45";
const CHIP_ACTIVE = "border-[#0066ff]/40 bg-[#eff6ff] font-semibold text-[#0058db]";
const DAY_CHIP = "inline-flex size-[34px] cursor-pointer items-center justify-center rounded-lg border border-slate-900/[0.1] bg-white text-[12.5px] font-medium text-slate-600 transition-colors duration-[130ms] hover:border-slate-900/[0.22]";
const LABEL = "text-[13.5px] font-semibold text-slate-900";

const WEEKDAYS = [
  { value: 1, label: "一" }, { value: 2, label: "二" }, { value: 3, label: "三" },
  { value: 4, label: "四" }, { value: 5, label: "五" }, { value: 6, label: "六" },
  { value: 7, label: "日" },
] as const;

export default function PreferenceSettings() {
  const [saved, setSaved] = useState<Preferences | null>(null);
  const [draft, setDraft] = useState<PreparationPreferences>(DEFAULT_PREPARATION);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const busy = useRef(false);
  const showToast = useSettingsToast();

  const load = useCallback(async () => {
    if (busy.current) return;
    busy.current = true; setLoading(true); setError(null);
    try {
      const value = await fetchPreferences();
      setSaved(value); setDraft({ ...value.preparation, preferred_days: [...value.preparation.preferred_days] });
    } catch {
      setError("暂时无法读取准备偏好。请重新读取后再保存，避免覆盖已有设置。");
    } finally { busy.current = false; setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  function change(values: Partial<PreparationPreferences>) {
    setDraft((previous) => ({ ...previous, ...values }));
  }

  function toggleDay(day: number) {
    setDraft((previous) => {
      const exists = previous.preferred_days.includes(day);
      const next = exists
        ? previous.preferred_days.filter((item) => item !== day)
        : [...previous.preferred_days, day].sort((left, right) => left - right);
      /* 后端要求至少一天：不让用户把练习日清空成无法保存的状态。 */
      return next.length ? { ...previous, preferred_days: next } : previous;
    });
  }

  async function save(): Promise<boolean> {
    if (!saved || saving || busy.current || !dirty) return false;
    busy.current = true; setSaving(true); setError(null);
    try {
      const result = await savePreferences(
        saved.revision,
        { time_budget_seconds: saved.time_budget_seconds, timezone: saved.timezone },
        saved.reminders, saved.learning_updates, draft,
      );
      setSaved(result); setDraft({ ...result.preparation, preferred_days: [...result.preparation.preferred_days] });
      showToast("偏好设置已保存");
      return true;
    } catch (cause) {
      const collided = cause instanceof PreferencesApiError && cause.status === 409;
      setError(collided
        ? "准备偏好已在其他位置更新。你的选择已保留，请先重新读取最新设置，再确认修改。"
        : "偏好保存未完成，已保留你的选择。请检查连接后重试。");
      return false;
    } finally { busy.current = false; setSaving(false); }
  }

  const dirty = saved ? (
    draft.feedback_tone !== saved.preparation.feedback_tone ||
    draft.daily_minutes !== saved.preparation.daily_minutes ||
    draft.global_note !== saved.preparation.global_note ||
    draft.notify_report_done !== saved.preparation.notify_report_done ||
    draft.notify_overdue !== saved.preparation.notify_overdue ||
    [...draft.preferred_days].sort().join() !== [...saved.preparation.preferred_days].sort().join()
  ) : false;

  /* 还原到后端最后一次读到的偏好；不动正在显示的错误以外的任何状态。 */
  const revert = useCallback(() => {
    if (saved) setDraft(saved.preparation);
    setError(null);
  }, [saved]);

  useUnsavedGuard({ dirty, saving, save, revert });

  if (loading) {
    return (
      <section className={cn(CARD, "p-6")}>
        <p className="m-0 flex items-center gap-2 text-[13px] text-slate-500" role="status">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取准备偏好…
        </p>
      </section>
    );
  }

  if (error && !saved) {
    return (
      <section className={cn(CARD, "p-6")}>
        <p className="m-0 text-[13px] text-rose-600" role="alert">{error}</p>
        <button type="button" onClick={() => void load()} className={cn(BTN_SECONDARY, "mt-3 h-9 px-4")}>重新读取</button>
      </section>
    );
  }

  return (
    <section className={cn(CARD, "overflow-hidden")}>
      <fieldset disabled={saving} className="m-0 min-w-0 border-0 space-y-6 p-6 sm:p-7">
        <div className="space-y-2.5">
          <span className={LABEL}>报告反馈风格</span>
          <div className="flex flex-wrap items-center gap-2">
            {FEEDBACK_TONES.map((tone) => (
              <button
                key={tone.value}
                type="button"
                onClick={() => change({ feedback_tone: tone.value as FeedbackTone })}
                className={cn(CHIP, draft.feedback_tone === tone.value && CHIP_ACTIVE)}
              >
                {tone.label}
              </button>
            ))}
          </div>
        </div>

        <div className={cn("grid grid-cols-1 gap-6 border-t pt-6 sm:grid-cols-2", HAIRLINE)}>
          <div className="space-y-2.5">
            <span className={LABEL}>每日练习目标</span>
            <div className="flex flex-wrap items-center gap-1.5">
              {DAILY_MINUTES.map((minutes) => (
                <button
                  key={minutes}
                  type="button"
                  onClick={() => change({ daily_minutes: minutes as DailyMinutes })}
                  className={cn(CHIP, "shrink-0 whitespace-nowrap px-3 tabular-nums", draft.daily_minutes === minutes && CHIP_ACTIVE)}
                >
                  {minutes} 分钟
                </button>
              ))}
            </div>
          </div>
          <div className="space-y-2.5">
            <span className={LABEL}>偏好练习日</span>
            <div className="flex items-center gap-1.5">
              {WEEKDAYS.map((day) => (
                <button
                  key={day.value}
                  type="button"
                  onClick={() => toggleDay(day.value)}
                  aria-pressed={draft.preferred_days.includes(day.value)}
                  className={cn(DAY_CHIP, draft.preferred_days.includes(day.value) && CHIP_ACTIVE)}
                >
                  {day.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className={cn("space-y-2 border-t pt-6", HAIRLINE)}>
          <label htmlFor="global-note" className={LABEL}>
            全局补充要求 <span className="ml-1 font-normal text-slate-400">选填</span>
          </label>
          <textarea
            id="global-note"
            value={draft.global_note}
            maxLength={2000}
            onChange={(event) => change({ global_note: event.target.value })}
            placeholder="例如：追问尽量结合我做过的 Java 高并发项目，减少空泛八股。"
            className={cn(INPUT, "min-h-[82px] resize-none px-[13px] py-2.5 leading-[1.6]")}
          />
        </div>

        {/* 宽屏下两条提醒并排：左列加竖分隔线与右侧拉开距离，避免两行读起来串行。 */}
        <div className={cn("grid grid-cols-1 divide-y border-t pt-4 md:grid-cols-2 md:gap-x-10 md:divide-y-0", DIVIDE, HAIRLINE)}>
          <div className={cn("flex items-center justify-between gap-6 pb-4 md:border-r md:pb-0 md:pr-8", HAIRLINE)}>
            <div className="min-w-0">
              <div className="text-[13.5px] font-medium text-slate-900">报告生成完成提醒</div>
              <div className={cn(HINT, "mt-0.5")}>后台任务跑完后在页面内提示你查看。</div>
            </div>
            <Toggle checked={draft.notify_report_done} onChange={(next) => change({ notify_report_done: next })} label="切换报告完成提醒" />
          </div>
          <div className="flex items-center justify-between gap-6 pt-4 md:pt-0">
            <div className="min-w-0">
              <div className="text-[13.5px] font-medium text-slate-900">逾期练习轻提醒</div>
              <div className={cn(HINT, "mt-0.5")}>在「每日安排」中标出过期的待完成项。</div>
            </div>
            <Toggle checked={draft.notify_overdue} onChange={(next) => change({ notify_overdue: next })} label="切换逾期练习提醒" />
          </div>
        </div>
      </fieldset>

      <div className={cn("flex items-center justify-end gap-3 border-t bg-[#fafbfc] px-6 py-4 sm:px-7", HAIRLINE)}>
        {error ? (
          <span className="mr-auto flex min-w-0 items-start gap-1 text-[12px] leading-[1.5] text-rose-600" role="alert">
            <AlertCircle className="mt-[1px] size-3.5 shrink-0" aria-hidden="true" />{error}
          </span>
        ) : dirty ? (
          <span className="mr-auto text-[12px] text-slate-400">有未保存的改动</span>
        ) : null}
        {dirty ? (
          <button type="button" onClick={revert} disabled={saving} className={cn(BTN_SECONDARY, "h-9 px-4 text-[13px]")}>还原</button>
        ) : null}
        <SaveButton idle={!dirty} busy={saving} onClick={() => void save()} />
      </div>
    </section>
  );
}
