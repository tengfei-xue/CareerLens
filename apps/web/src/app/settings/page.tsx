"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "../../components/ui/shadcn/button";
import { Surface, SurfaceHead } from "../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { useConfirm } from "../../components/ui/use-confirm";
import {
  DEFAULT_LEARNING_UPDATES, DEFAULT_PREFERENCES, DEFAULT_REMINDERS, fetchPreferences, formatPreferenceTime,
  PreferencesApiError, savePreferences, TIMEZONES, type DisplayTimezone, type LearningUpdatePreferences,
  type Preferences, type PreferenceValues, type TaskReminderPreferences,
} from "../../lib/preferences-api";

/* One settings row: label on the left, control on the right, separated by a
   hairline. Rows inside one surface read as a list of settings, the way a
   system settings pane does, instead of a two-column form with loose fields.
   The hairline belongs to the row, not to each cell: when it was drawn per
   cell and the cells were centred, a row whose two sides differ in height put
   its two hairlines at different heights, so one row read as two. The label
   now aligns with the first control line, so a label next to three checkboxes
   reads as the name of the group instead of floating beside the middle one. */
const ROW = "m-0 grid min-w-0 grid-cols-[200px_minmax(0,1fr)] items-start gap-x-8 border-t border-line-quiet py-3.5 first:border-t-0 max-[720px]:grid-cols-[minmax(0,1fr)] max-[720px]:gap-x-0 max-[720px]:gap-y-2 max-[720px]:py-3";
const FIELD_LABEL = "block min-w-0 pt-1.5 text-15 leading-(--line-body) text-ink";
/* Choices are selectable chips, not bare browser controls: the whole chip is
   the hit area, and the chosen one carries the accent so the current setting
   can be read at a glance. */
const RADIO_GROUP = "m-0 flex min-w-0 flex-wrap gap-2 border-0 p-0 [&_label]:inline-flex [&_label]:min-h-9 [&_label]:cursor-pointer [&_label]:items-center [&_label]:gap-2 [&_label]:rounded-control [&_label]:border [&_label]:border-line-strong [&_label]:bg-paper [&_label]:px-3.5 [&_label]:text-15 [&_label]:transition-colors [&_label]:hover:border-action/50 [&_label]:has-checked:border-action [&_label]:has-checked:bg-action-tint [&_label]:has-checked:font-(--weight-control) [&_label]:has-checked:text-action-text max-[720px]:[&_label]:min-h-(--touch-min) [&_input]:sr-only";
/* 同一组里的选项必须挨在一起：每个选项 min-h-10 撑开成一整行，再叠上
   [&>*+*]:border-t 的分隔线，三个复选框看起来像三组彼此独立的设置，
   「任务提醒」这个组名也就悬在中间不知道属于谁。
   这里把选项收成紧凑的行，组内用很小的间距，组与组之间靠分隔线区分。 */
const CHECKBOX_GROUP = "m-0 flex min-w-0 flex-col border-0 p-0 [&_label]:flex [&_label]:w-fit [&_label]:cursor-pointer [&_label]:items-center [&_label]:gap-2.5 [&_label]:py-1.5 [&_label]:text-15 max-[720px]:[&_label]:min-h-(--touch-min) [&_input]:size-[18px] [&_input]:m-0 [&_input]:accent-action";
const SELECT = "h-(--control-h) w-full max-w-[400px] rounded-control border border-line-strong bg-paper px-3 text-14 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25 disabled:bg-surface-row disabled:text-ink-muted max-[720px]:h-(--touch-min)";

/* /settings is the preferences page itself. Privacy and account are separate
   routes, so opening settings shows one focused page instead of all three
   stacked together. */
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
  const busy = useRef(false);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const router = useRouter();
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
      /* 导航必须当场拦下，再问用户；先放行再弹窗会让未保存的修改直接丢失。 */
      event.preventDefault();
      event.stopPropagation();
      const href = url.pathname + url.search + url.hash;
      void (async () => {
        if (saving) return;
        if (await confirm({
          title: "放弃未保存的使用偏好？",
          description: "当前修改还没有保存，离开后会丢失。",
          confirmLabel: "放弃修改并离开",
          danger: true,
        })) router.push(href);
      })();
    };
    window.addEventListener("beforeunload", unload); document.addEventListener("click", navigate, true);
    return () => { window.removeEventListener("beforeunload", unload); document.removeEventListener("click", navigate, true); };
  }, [dirty, saving, confirm, router]);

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
  async function reload() {
    if (dirty && !(await confirm({
      title: "重新读取使用偏好？",
      description: "当前未保存的修改会被放弃。",
      confirmLabel: "放弃修改并重新读取",
    }))) return;
    void load();
  }
  async function resetDefaults() {
    if (!(await confirm({
      title: "恢复默认选项？",
      description: "会改成 10 分钟、中国标准时间，并关闭全部任务提醒和自动资料检查。点击「保存修改」后才会生效。",
      confirmLabel: "恢复默认",
    }))) return;
    setDraft(DEFAULT_PREFERENCES);
    setDraftReminders(DEFAULT_REMINDERS);
    setDraftLearningUpdates(DEFAULT_LEARNING_UPDATES);
    setNotice("已恢复默认选项，请保存后生效");
  }
  const saveState = notice || (dirty ? "有未保存的修改" : saved?.updated_at ? "已保存 · " + formatPreferenceTime(saved.updated_at, saved.timezone) : "当前设置已保存");

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
      {loading ? <LoadingRegion label="正在读取使用偏好…" /> : null}
      {error ? <ErrorNotice title={conflict ? "设置已更新" : "请求未完成"} actions={<Button variant="secondary" type="button" disabled={loading || saving} onClick={reload}>重新读取</Button>}>{error}</ErrorNotice> : null}
      {saved ? (
        <form className="flex w-full min-w-0 flex-1 scroll-mt-24 flex-col gap-6 *:min-w-0" id="preferences" onSubmit={(event) => void submit(event)} aria-busy={saving}>
          <div className="flex min-w-0 flex-col gap-5">
          <Surface labelledBy="defaults-heading">
            <SurfaceHead id="defaults-heading"
              title="默认设置"
              /* 保存状态原先接在标题后面同一行，18px 标题和 13px 状态连成「默认设置·已保存」，
                 读起来像一个词。挪到标题下方独立一行，层级由字号和位置表达。 */
              note={<span className={dirty ? "text-warning" : undefined} role="status">{saveState}</span>}
              action={<>
                <Button variant="quiet" size="sm" type="button" disabled={saving || loading} onClick={resetDefaults}>恢复默认</Button>
                {dirty || saving ? <Button type="submit" disabled={!dirty || saving || loading || conflict}>{saving ? "正在保存…" : "保存修改"}</Button> : null}
              </>} />
            <div className="flex min-w-0 flex-col">
              <div className={ROW}>
                <span className={FIELD_LABEL} id="budget-label">单次准备时长上限</span>
                <div className="min-w-0">
                  <fieldset className={RADIO_GROUP} aria-labelledby="budget-label" disabled={saving || loading}>
                    {[600, 1200, 1800].map((seconds) => <label key={seconds}><input type="radio" name="default-duration" checked={draft.time_budget_seconds === seconds} onChange={() => change({ time_budget_seconds: seconds as 600 | 1200 | 1800 })} />{seconds / 60} 分钟</label>)}
                  </fieldset>
                </div>
              </div>
              <div className={ROW}>
                <label className={FIELD_LABEL} htmlFor="display-timezone">时区</label>
                <div className="min-w-0">
                  <select className={SELECT} id="display-timezone" disabled={saving || loading} value={draft.timezone} onChange={(event) => change({ timezone: event.target.value as DisplayTimezone })}>{TIMEZONES.map((zone) => <option key={zone.value} value={zone.value}>{zone.label}</option>)}</select>
                </div>
              </div>
            </div>
          </Surface>
          <Surface labelledBy="notifications-heading">
            <SurfaceHead id="notifications-heading" title="提醒与更新" />
            <div className="flex min-w-0 flex-col">
              <div className={ROW}>
                <span className={FIELD_LABEL} id="task-reminders-label">任务提醒</span>
                <div className="min-w-0">
                  <fieldset className={CHECKBOX_GROUP} aria-labelledby="task-reminders-label" disabled={saving || loading}>
                    <label><input type="checkbox" checked={draftReminders.questions} onChange={(event) => changeReminder("questions", event.target.checked)} />需要我补充信息</label>
                    <label><input type="checkbox" checked={draftReminders.results} onChange={(event) => changeReminder("results", event.target.checked)} />报告已生成</label>
                    <label><input type="checkbox" checked={draftReminders.interrupted} onChange={(event) => changeReminder("interrupted", event.target.checked)} />任务中断</label>
                  </fieldset>
                </div>
              </div>
              <div className={ROW}>
                <span className={FIELD_LABEL} id="learning-updates-label">资料更新</span>
                <div className="min-w-0">
                  <fieldset className={CHECKBOX_GROUP} aria-labelledby="learning-updates-label" disabled={saving || loading}>
                    <label><input type="checkbox" checked={draftLearningUpdates.enabled} onChange={(event) => changeLearningEnabled(event.target.checked)} />自动检查资料</label>
                    {/* 这一项依赖上一项：没开自动检查就没有新资料可提醒。
                        只把它置灰会让用户以为坏了，说清依赖关系。
                        说明放在 label 外面：放进 label 会把复选框的无障碍名称撑成一长串。 */}
                    <label><input type="checkbox" checked={draftLearningUpdates.notify_new} disabled={!draftLearningUpdates.enabled} onChange={(event) => changeLearningNotify(event.target.checked)} />发现新资料时在首页提醒</label>
                    {draftLearningUpdates.enabled ? null : <p className="m-0 text-12 leading-[1.6] text-ink-muted">先开启「自动检查资料」，才能勾选这一项。</p>}
                  </fieldset>
                </div>
              </div>
            </div>
          </Surface>
          </div>
        </form>
      ) : null}
      {confirmDialog}
    </div>
  );
}
