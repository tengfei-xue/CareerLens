"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "../../components/ui/shadcn/button";
import { Surface, SurfaceHead } from "../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import {
  DEFAULT_LEARNING_UPDATES, DEFAULT_PREFERENCES, DEFAULT_REMINDERS, fetchPreferences, formatPreferenceTime,
  PreferencesApiError, savePreferences, TIMEZONES, type DisplayTimezone, type LearningUpdatePreferences,
  type Preferences, type PreferenceValues, type TaskReminderPreferences,
} from "../../lib/preferences-api";

const FIELD = "m-0 grid min-w-0 items-start justify-start grid-cols-[140px_minmax(0,1fr)] gap-x-8 gap-y-4 [&>*]:min-w-0 max-[720px]:grid-cols-[minmax(0,1fr)] max-[720px]:gap-x-0";
const FIELD_LABEL = "block min-w-0 pt-1 text-13 font-(--weight-control) leading-(--line-body) text-ink-secondary";
const RADIO_GROUP = "m-0 flex min-w-0 flex-wrap gap-x-5 gap-y-2 border-0 p-0 [&_label]:inline-flex [&_label]:min-h-(--control-h-lg) [&_label]:cursor-pointer [&_label]:items-center [&_label]:gap-2 [&_label]:text-14 max-[720px]:[&_label]:min-h-(--touch-min) [&_input]:size-[18px] [&_input]:m-0 [&_input]:accent-action";
const CHECKBOX_GROUP = "m-0 flex min-w-0 flex-col gap-0.5 border-0 p-0 [&_label]:inline-flex [&_label]:min-h-8 [&_label]:cursor-pointer [&_label]:items-center [&_label]:gap-2 [&_label]:text-14 max-[720px]:[&_label]:min-h-(--touch-min) [&_input]:size-[16px] [&_input]:m-0 [&_input]:accent-action";
const HINT = "m-0 mt-1.5 max-w-[62ch] text-12 leading-relaxed text-ink-muted [&:first-child]:mt-0";
const SELECT = "w-full max-w-[400px] min-h-(--control-h-lg) rounded-control border border-line-strong bg-paper px-3 py-2 text-14 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25 disabled:bg-surface-row disabled:text-ink-muted max-[720px]:min-h-(--touch-min)";
const RELATED = "flex min-w-0 flex-wrap items-center justify-between gap-x-8 gap-y-2 border-t border-line pt-4";

export default function SettingsPage() {
  const [saved, setSaved] = useState<Preferences | null>(null);
  const [draft, setDraft] = useState<PreferenceValues>(DEFAULT_PREFERENCES);
  const [draftReminders, setDraftReminders] = useState<TaskReminderPreferences>(DEFAULT_REMINDERS);
  const [draftLearningUpdates, setDraftLearningUpdates] = useState<LearningUpdatePreferences>(DEFAULT_LEARNING_UPDATES);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [now] = useState(() => new Date().toISOString());
  const busy = useRef(false);
  const dirty = Boolean(saved && (
    saved.time_budget_seconds !== draft.time_budget_seconds ||
    saved.timezone !== draft.timezone ||
    saved.reminders.questions !== draftReminders.questions ||
    saved.reminders.results !== draftReminders.results ||
    saved.reminders.interrupted !== draftReminders.interrupted ||
    saved.learning_updates.enabled !== draftLearningUpdates.enabled ||
    saved.learning_updates.notify_new !== draftLearningUpdates.notify_new
  ));

  const load = useCallback(async () => {
    if (busy.current) return;
    busy.current = true; setLoading(true); setError(null);
    try {
      const value = await fetchPreferences();
      setSaved(value); setDraft({ time_budget_seconds: value.time_budget_seconds, timezone: value.timezone });
      setDraftReminders({ ...value.reminders });
      setDraftLearningUpdates({ ...value.learning_updates });
      setConflict(false); setNotice("");
    } catch { setError("暂时无法读取使用偏好。请重新读取后再保存，避免覆盖已有设置。"); }
    finally { busy.current = false; setLoading(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!dirty && !saving) return;
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    const navigate = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!link || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || link.getAttribute("target") === "_blank") return;
      const url = new URL(link.getAttribute("href")!, window.location.href);
      if (url.pathname === window.location.pathname && url.search === window.location.search) return;
      if (saving || !window.confirm("使用偏好尚未保存，确定放弃修改并离开吗？")) { event.preventDefault(); event.stopPropagation(); }
    };
    window.addEventListener("beforeunload", unload); document.addEventListener("click", navigate, true);
    return () => { window.removeEventListener("beforeunload", unload); document.removeEventListener("click", navigate, true); };
  }, [dirty, saving]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!saved || busy.current || !dirty || conflict) return;
    busy.current = true; setSaving(true); setError(null); setNotice("");
    try {
      const result = await savePreferences(saved.revision, draft, draftReminders, draftLearningUpdates);
      setSaved(result); setDraft({ time_budget_seconds: result.time_budget_seconds, timezone: result.timezone });
      setDraftReminders({ ...result.reminders });
      setDraftLearningUpdates({ ...result.learning_updates });
      setNotice("使用偏好已保存");
    } catch (cause) {
      const collided = cause instanceof PreferencesApiError && cause.status === 409;
      setConflict(collided);
      setError(collided ? "使用偏好已在其他位置更新。你的选择已保留，请先重新读取最新设置，再确认修改。" : "偏好保存未完成，已保留你的选择。请检查连接后重试。");
    } finally { busy.current = false; setSaving(false); }
  }
  function change(values: Partial<PreferenceValues>) { setDraft((value) => ({ ...value, ...values })); setNotice(""); }
  function changeReminder(key: keyof TaskReminderPreferences, checked: boolean) {
    setDraftReminders((value) => ({ ...value, [key]: checked })); setNotice("");
  }
  function changeLearningEnabled(enabled: boolean) {
    setDraftLearningUpdates((value) => ({ enabled, notify_new: enabled ? value.notify_new : false })); setNotice("");
  }
  function changeLearningNotify(notifyNew: boolean) {
    setDraftLearningUpdates((value) => ({ ...value, notify_new: notifyNew })); setNotice("");
  }
  function reload() { if (!dirty || window.confirm("重新读取将放弃当前未保存的修改，是否继续？")) void load(); }
  function resetDefaults() {
    if (!window.confirm("将表单恢复为10分钟、中国标准时间、全部任务提醒和自动学习资料检查关闭，点击保存后生效。是否继续？")) return;
    setDraft(DEFAULT_PREFERENCES);
    setDraftReminders(DEFAULT_REMINDERS);
    setDraftLearningUpdates(DEFAULT_LEARNING_UPDATES);
    setNotice("已恢复默认选项，请保存后生效");
  }
  const saveState = notice || (dirty ? "有未保存的修改" : saved?.updated_at ? "上次保存 " + formatPreferenceTime(saved.updated_at, saved.timezone) : "正在使用默认偏好");

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
      {loading ? <LoadingRegion label="正在读取使用偏好…" /> : null}
      {error ? <ErrorNotice title={conflict ? "设置已更新" : "请求未完成"} actions={<Button variant="secondary" type="button" disabled={loading || saving} onClick={reload}>重新读取</Button>}>{error}</ErrorNotice> : null}
      {saved ? (
        <form className="flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0" id="preferences-form" onSubmit={(event) => void submit(event)} aria-busy={saving}>
          <div className="grid min-w-0 gap-6 min-lg:grid-cols-[minmax(0,1fr)_296px] min-lg:items-start">
          <div className="flex min-w-0 flex-col gap-5">
          <Surface labelledBy="defaults-heading">
            <SurfaceHead id="defaults-heading" title="准备默认" note="只影响之后创建的任务，不修改已有任务。"
              action={<>
                <Button variant="quiet" size="sm" type="button" disabled={saving || loading} onClick={resetDefaults}>恢复默认</Button>
                <Button type="submit" size="sm" disabled={!dirty || saving || loading || conflict}>{saving ? "正在保存…" : "保存偏好"}</Button>
              </>} />
            <div className={FIELD}>
              <span className={FIELD_LABEL} id="budget-label">单次准备时长上限</span>
              <div className="min-w-0">
                <fieldset className={RADIO_GROUP} aria-labelledby="budget-label" disabled={saving || loading}>
                  {[600, 1200].map((seconds) => <label key={seconds}><input type="radio" name="default-duration" checked={draft.time_budget_seconds === seconds} onChange={() => change({ time_budget_seconds: seconds as 600 | 1200 })} />{seconds / 60} 分钟</label>)}
                </fieldset>
                <p className={HINT}>每周学习时间请在<Link href="/preparation">准备计划</Link>安排。</p>
              </div>
              <label className={FIELD_LABEL} htmlFor="display-timezone">时区</label>
              <div className="min-w-0">
                <select className={SELECT} id="display-timezone" disabled={saving || loading} value={draft.timezone} onChange={(event) => change({ timezone: event.target.value as DisplayTimezone })}>{TIMEZONES.map((zone) => <option key={zone.value} value={zone.value}>{zone.label}</option>)}</select>
                <p className={HINT + " tabular-nums"}>当前时间预览：{formatPreferenceTime(now, draft.timezone)}</p>
                <p className={HINT}>保存后用于准备任务与成果列表的日期显示。</p>
              </div>
            </div>
          </Surface>
          <Surface labelledBy="notifications-heading">
            <SurfaceHead id="notifications-heading" title="提醒与更新" note="勾选后待办显示在工作台，不发送站外通知。" />
            <div className={FIELD}>
              <span className={FIELD_LABEL} id="task-reminders-label">任务提醒</span>
              <div className="min-w-0">
                <fieldset className={CHECKBOX_GROUP} aria-labelledby="task-reminders-label" aria-describedby="task-reminders-hint" disabled={saving || loading}>
                  <label><input type="checkbox" checked={draftReminders.questions} onChange={(event) => changeReminder("questions", event.target.checked)} />需要我补充信息</label>
                  <label><input type="checkbox" checked={draftReminders.results} onChange={(event) => changeReminder("results", event.target.checked)} />准备成果已生成</label>
                  <label><input type="checkbox" checked={draftReminders.interrupted} onChange={(event) => changeReminder("interrupted", event.target.checked)} />任务中断</label>
                </fieldset>
                <p className={HINT} id="task-reminders-hint">相关待办会显示在<Link href="/">工作台</Link>。</p>
              </div>
              <span className={FIELD_LABEL} id="learning-updates-label">学习资料更新</span>
              <div className="min-w-0">
                <fieldset className={CHECKBOX_GROUP} aria-labelledby="learning-updates-label" aria-describedby="learning-updates-hint" disabled={saving || loading}>
                  <label><input type="checkbox" checked={draftLearningUpdates.enabled} onChange={(event) => changeLearningEnabled(event.target.checked)} />自动检查学习资料</label>
                  <label><input type="checkbox" checked={draftLearningUpdates.notify_new} disabled={!draftLearningUpdates.enabled} onChange={(event) => changeLearningNotify(event.target.checked)} />发现新资料时在工作台提醒</label>
                </fieldset>
                <p className={HINT} id="learning-updates-hint">启用后，系统会从最近保存的有效岗位提取一个技术方向，定期检查 GitHub 公开仓库。只发送技术关键词，不发送简历或完整岗位文本。</p>
                <p className={HINT}>你也可以继续在<Link href="/sources">学习资料</Link>手动查找、保存资料并管理成果引用。</p>
              </div>
            </div>
          </Surface>
          </div>
          <aside className="grid min-w-0 content-start gap-4 min-lg:sticky min-lg:top-[calc(var(--topbar-height)+24px)]" aria-label="当前设置状态">
            <Surface labelledBy="settings-state-heading">
              <SurfaceHead id="settings-state-heading" title="当前状态" />
              <dl className="m-0 grid gap-0 px-5 py-2 text-13 max-md:px-4">
                <div className="flex items-baseline justify-between gap-4 border-b border-line-quiet py-2.5">
                  <dt className="m-0 text-ink-muted">保存状态</dt>
                  <dd className={"m-0 max-w-[60%] text-right " + (dirty ? "text-warning" : "text-ink")}>{saveState}</dd>
                </div>
                <div className="flex items-baseline justify-between gap-4 border-b border-line-quiet py-2.5">
                  <dt className="m-0 text-ink-muted">单次时长</dt>
                  <dd className="m-0 tabular-nums text-ink">{draft.time_budget_seconds / 60} 分钟</dd>
                </div>
                <div className="flex items-baseline justify-between gap-4 border-b border-line-quiet py-2.5">
                  <dt className="m-0 text-ink-muted">时区</dt>
                  <dd className="m-0 text-right text-ink">{TIMEZONES.find((zone) => zone.value === draft.timezone)?.label ?? draft.timezone}</dd>
                </div>
                <div className="flex items-baseline justify-between gap-4 py-2.5">
                  <dt className="m-0 text-ink-muted">上次保存</dt>
                  <dd className="m-0 text-right tabular-nums text-ink-secondary">{saved.updated_at ? formatPreferenceTime(saved.updated_at, saved.timezone) : "尚未保存"}</dd>
                </div>
              </dl>
              <p className="m-0 border-t border-line-quiet px-5 py-2.5 text-12 leading-[1.6] text-ink-muted max-md:px-4" role="status">{notice || "修改后点「保存偏好」生效。"}</p>
            </Surface>
            <Surface labelledBy="settings-scope-heading">
              <SurfaceHead id="settings-scope-heading" title="改动范围" />
              <p className="m-0 px-5 py-3 text-12 leading-[1.7] text-ink-secondary max-md:px-4">这些偏好只影响之后创建的准备任务。已提交或进行中的任务保持原有设置，不会因为这里的改动重新执行。</p>
            </Surface>
          </aside>
          </div>
          <footer className={RELATED}>
            <span className="flex min-w-0 flex-wrap items-center gap-x-2 text-12 text-ink-muted">
              <span>界面语言</span>
              <span className="text-ink-secondary">简体中文</span>
              <span aria-hidden="true">·</span>
              <span>切换尚未开放</span>
            </span>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-1">
              <Link className="text-13 font-(--weight-control) text-ink-secondary no-underline underline-offset-3 hover:text-action hover:underline" href="/settings/account">账号与安全</Link>
              <Link className="text-13 font-(--weight-control) text-ink-secondary no-underline underline-offset-3 hover:text-action hover:underline" href="/settings/privacy">数据与隐私</Link>
            </div>
          </footer>
        </form>
      ) : null}
    </div>
  );
}
