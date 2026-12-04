"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "../../components/ui/shadcn/button";
import { Surface, SurfaceHead } from "../../components/ui/page-header";
import SettingsSection from "../../components/settings/settings-section";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import {
  DEFAULT_LEARNING_UPDATES, DEFAULT_PREFERENCES, DEFAULT_REMINDERS, fetchPreferences, formatPreferenceTime,
  PreferencesApiError, savePreferences, TIMEZONES, type DisplayTimezone, type LearningUpdatePreferences,
  type Preferences, type PreferenceValues, type TaskReminderPreferences,
} from "../../lib/preferences-api";

const SECTION = "grid gap-x-14 gap-y-3 py-5 lg:grid-cols-[minmax(0,220px)_minmax(0,1fr)] [&>h2]:text-14 [&>h2]:font-(--weight-section) [&>h2]:tracking-normal";
const ROW = "grid gap-2";
const ROW_LABEL = "flex items-center text-13 font-(--weight-control) leading-(--line-body) text-ink-secondary";
const RADIO_GROUP = "m-0 flex min-w-0 flex-wrap gap-x-5 gap-y-2 border-0 p-0 [&_label]:inline-flex [&_label]:min-h-(--control-h-lg) [&_label]:cursor-pointer [&_label]:items-center [&_label]:gap-2 [&_label]:text-14 max-[720px]:[&_label]:min-h-(--touch-min) [&_input]:size-[18px] [&_input]:m-0 [&_input]:accent-action";
const CHECKBOX_GROUP = "m-0 flex min-w-0 flex-col gap-2 border-0 p-0 [&_label]:inline-flex [&_label]:min-h-(--control-h-lg) [&_label]:cursor-pointer [&_label]:items-center [&_label]:gap-2 [&_label]:text-14 max-[720px]:[&_label]:min-h-(--touch-min) [&_input]:size-[18px] [&_input]:m-0 [&_input]:accent-action";
const HINT = "m-0 mt-2 max-w-[62ch] text-13 leading-relaxed text-ink-muted [&:first-child]:mt-0";
const SELECT = "w-full max-w-[400px] min-h-(--control-h-lg) rounded-control border border-line-strong bg-paper px-3 py-2 text-14 text-ink outline-none focus:border-action focus:ring-[3px] focus:ring-(--focus-ring-color)/25 disabled:bg-surface-row disabled:text-ink-muted max-[720px]:min-h-(--touch-min)";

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
  const saveState = notice || (dirty ? "有未保存的修改" : saved?.updated_at ? "上次保存 " + formatPreferenceTime(saved.updated_at, saved.timezone) : "正在使用默认偏好");

  return <>
    <SettingsSection description="让每次面试准备按你的习惯开始。" />
    {loading ? <LoadingRegion label="正在读取使用偏好…" /> : null}
    {error ? <ErrorNotice title={conflict ? "设置已更新" : "请求未完成"} actions={<Button variant="secondary" type="button" disabled={loading || saving} onClick={reload}>重新读取</Button>}>{error}</ErrorNotice> : null}
    {saved ? <form className="grid w-full min-w-0 gap-5 xl:grid-cols-[minmax(0,1fr)_320px] xl:items-start" id="preferences-form" onSubmit={(event) => void submit(event)} aria-busy={saving}>
      <div className="grid min-w-0 gap-5">
        <Surface labelledBy="defaults-heading">
          <SurfaceHead id="defaults-heading" title="默认任务设置" note="单次创建时仍可调整" />
          <div className="grid min-w-0 gap-4 pt-3">
            <div className={ROW}>
              <span className={ROW_LABEL} id="budget-label">Agent 任务时长上限</span>
              <div className="min-w-0"><fieldset className={RADIO_GROUP} aria-labelledby="budget-label" disabled={saving || loading}>
                {[600, 1200].map((seconds) => <label key={seconds}><input type="radio" name="default-duration" checked={draft.time_budget_seconds === seconds} onChange={() => change({ time_budget_seconds: seconds as 600 | 1200 })} />{seconds / 60} 分钟</label>)}
              </fieldset><p className={HINT}>不修改已有任务。每周学习时间请在<Link href="/preparation">准备计划</Link>安排。</p></div>
            </div>
          </div>
        </Surface>
        <Surface labelledBy="notifications-heading">
          <SurfaceHead id="notifications-heading" title="任务提醒" note="勾选后待办显示在工作台，不发送站外通知" />
          <div className="grid min-w-0 gap-4 pt-3">
            <div className={ROW}>
              <span className={ROW_LABEL} id="task-reminders-label">提醒我</span>
              <div className="min-w-0">
                <fieldset className={RADIO_GROUP} aria-labelledby="task-reminders-label" aria-describedby="task-reminders-hint" disabled={saving || loading}>
                  <label><input type="checkbox" checked={draftReminders.questions} onChange={(event) => changeReminder("questions", event.target.checked)} />需要我补充信息</label>
                  <label><input type="checkbox" checked={draftReminders.results} onChange={(event) => changeReminder("results", event.target.checked)} />准备成果已生成</label>
                  <label><input type="checkbox" checked={draftReminders.interrupted} onChange={(event) => changeReminder("interrupted", event.target.checked)} />任务中断</label>
                </fieldset>
                <p className={HINT} id="task-reminders-hint">相关待办会显示在<Link href="/">工作台</Link>。</p>
              </div>
            </div>
          </div>
        </Surface>
        <Surface labelledBy="resources-heading">
          <SurfaceHead id="resources-heading" title="学习资料更新" note="按最近保存的岗位方向检查公开仓库" />
          <div className="grid min-w-0 gap-4 pt-3">
            <div className={ROW}>
              <span className={ROW_LABEL} id="learning-updates-label">自动检查</span>
              <div className="min-w-0">
                <fieldset className={CHECKBOX_GROUP} aria-labelledby="learning-updates-label" aria-describedby="learning-updates-hint" disabled={saving || loading}>
                  <label><input type="checkbox" checked={draftLearningUpdates.enabled} onChange={(event) => changeLearningEnabled(event.target.checked)} />自动检查学习资料</label>
                  <label><input type="checkbox" checked={draftLearningUpdates.notify_new} disabled={!draftLearningUpdates.enabled} onChange={(event) => changeLearningNotify(event.target.checked)} />发现新资料时在工作台提醒</label>
                </fieldset>
                <p className={HINT} id="learning-updates-hint">启用后，系统会从最近保存的有效岗位提取一个技术方向，定期检查 GitHub 公开仓库。只发送技术关键词，不发送简历或完整岗位文本。新资料提醒显示在<Link href="/">工作台</Link>，不会发送站外通知。</p>
                <p className={HINT}>你也可以继续在<Link href="/sources">学习资料</Link>手动查找、保存资料并管理成果引用。</p>
              </div>
            </div>
          </div>
        </Surface>
        <Surface labelledBy="display-heading">
          <SurfaceHead id="display-heading" title="显示" note="界面语言与日期显示时区" />
          <div className="grid min-w-0 gap-4 pt-3">
            <div className={ROW}><label className={ROW_LABEL} htmlFor="display-language">界面语言</label><div className="min-w-0"><select className={SELECT} id="display-language" disabled aria-describedby="language-hint"><option>简体中文</option></select><p className={HINT} id="language-hint">当前提供简体中文界面。</p></div></div>
            <div className={ROW}><label className={ROW_LABEL} htmlFor="display-timezone">时区</label><div className="min-w-0"><select className={SELECT} id="display-timezone" disabled={saving || loading} value={draft.timezone} onChange={(event) => change({ timezone: event.target.value as DisplayTimezone })}>{TIMEZONES.map((zone) => <option key={zone.value} value={zone.value}>{zone.label}</option>)}</select><p className={HINT + " tabular-nums"}>当前时间预览：{formatPreferenceTime(now, draft.timezone)}</p><p className={HINT}>保存后用于准备任务与成果列表的日期显示。</p></div></div>
          </div>
        </Surface>
      </div>
      <aside className="grid min-w-0 content-start gap-3 xl:sticky xl:top-20" aria-label="保存偏好">
        <Surface>
          <SurfaceHead title="保存" note="修改只影响之后创建的任务" />
          <div className="grid gap-2.5 pt-3">
            <span className={"text-12 leading-[1.6] " + (dirty ? "text-warning" : "text-ink-muted")} role="status" aria-live="polite">{saveState}</span>
            <Button type="submit" disabled={!dirty || saving || loading || conflict}>{saving ? "正在保存…" : "保存偏好"}</Button>
            <Button variant="quiet" size="sm" type="button" disabled={saving || loading} onClick={() => { if (window.confirm("将表单恢复为10分钟、中国标准时间、全部任务提醒和自动学习资料检查关闭，点击保存后生效。是否继续？")) { setDraft(DEFAULT_PREFERENCES); setDraftReminders(DEFAULT_REMINDERS); setDraftLearningUpdates(DEFAULT_LEARNING_UPDATES); setNotice("已恢复默认选项，请保存后生效"); } }}>恢复默认</Button>
          </div>
        </Surface>
        <Surface>
          <SurfaceHead title="相关设置" note="不在本页的账号项" />
          <div className="grid pt-1">
            <Link className="border-b border-line-quiet py-2.5 text-13 text-ink no-underline hover:text-action" href="/settings/account">账号与安全</Link>
            <Link className="py-2.5 text-13 text-ink no-underline hover:text-action" href="/settings/privacy">数据与隐私</Link>
          </div>
        </Surface>
      </aside>
    </form> : null}
  </>;
}
