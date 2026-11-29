"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import PageHeader from "../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import {
  DEFAULT_LEARNING_UPDATES, DEFAULT_PREFERENCES, DEFAULT_REMINDERS, fetchPreferences, formatPreferenceTime,
  PreferencesApiError, savePreferences, TIMEZONES, type DisplayTimezone, type LearningUpdatePreferences,
  type Preferences, type PreferenceValues, type TaskReminderPreferences,
} from "../../lib/preferences-api";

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
    <PageHeader title="使用偏好" subtitle="让每次面试准备按你的习惯开始。" actions={saved ? <>
      <button className="btn btn-primary" type="submit" form="preferences-form" disabled={!dirty || saving || loading || conflict}>{saving ? "正在保存…" : "保存偏好"}</button>
      <button className="btn btn-secondary" type="button" disabled={saving || loading} onClick={() => { if (window.confirm("将表单恢复为10分钟、中国标准时间、全部任务提醒和自动学习资料检查关闭，点击保存后生效。是否继续？")) { setDraft(DEFAULT_PREFERENCES); setDraftReminders(DEFAULT_REMINDERS); setDraftLearningUpdates(DEFAULT_LEARNING_UPDATES); setNotice("已恢复默认选项，请保存后生效"); } }}>恢复默认</button>
      <span className={"settings-save-state" + (dirty ? " is-dirty" : "")} role="status" aria-live="polite">{saveState}</span>
    </> : null} />
    {loading ? <LoadingRegion label="正在读取使用偏好…" /> : null}
    {error ? <ErrorNotice title={conflict ? "设置已更新" : "请求未完成"} actions={<button type="button" className="btn btn-secondary" disabled={loading || saving} onClick={reload}>重新读取</button>}>{error}</ErrorNotice> : null}
    {saved ? <form id="preferences-form" onSubmit={(event) => void submit(event)} aria-busy={saving}>
      <section className="settings-section" aria-labelledby="defaults-heading">
        <h2 id="defaults-heading">默认任务设置</h2>
        <div className="settings-row">
          <span className="settings-field-label" id="budget-label">Agent 任务时长上限</span>
          <div><fieldset className="settings-radio-group" aria-labelledby="budget-label" disabled={saving || loading}>
            {[600, 1200].map((seconds) => <label key={seconds}><input type="radio" name="default-duration" checked={draft.time_budget_seconds === seconds} onChange={() => change({ time_budget_seconds: seconds as 600 | 1200 })} />{seconds / 60} 分钟</label>)}
          </fieldset><p>用于新建准备的默认时长，仍可在每次创建时调整。</p><p>不修改已有任务。每周学习时间请在<Link href="/preparation">准备计划</Link>安排。</p></div>
        </div>
      </section>
      <section className="settings-section" aria-labelledby="notifications-heading">
        <h2 id="notifications-heading">任务提醒</h2>
        <div className="settings-row">
          <span className="settings-field-label" id="task-reminders-label">提醒我</span>
          <div>
            <fieldset className="settings-radio-group" aria-labelledby="task-reminders-label" aria-describedby="task-reminders-hint" disabled={saving || loading}>
              <label><input type="checkbox" checked={draftReminders.questions} onChange={(event) => changeReminder("questions", event.target.checked)} />需要我补充信息</label>
              <label><input type="checkbox" checked={draftReminders.results} onChange={(event) => changeReminder("results", event.target.checked)} />准备成果已生成</label>
              <label><input type="checkbox" checked={draftReminders.interrupted} onChange={(event) => changeReminder("interrupted", event.target.checked)} />任务中断</label>
            </fieldset>
            <p id="task-reminders-hint">勾选后，相关待办会显示在<Link href="/">工作台</Link>，不会发送站外通知。</p>
          </div>
        </div>
      </section>
      <section className="settings-section" aria-labelledby="resources-heading">
        <h2 id="resources-heading">学习资料更新</h2>
        <div className="settings-row">
          <span className="settings-field-label" id="learning-updates-label">自动检查</span>
          <div>
            <fieldset className="settings-radio-group settings-checkbox-group" aria-labelledby="learning-updates-label" aria-describedby="learning-updates-hint" disabled={saving || loading}>
              <label><input type="checkbox" checked={draftLearningUpdates.enabled} onChange={(event) => changeLearningEnabled(event.target.checked)} />自动检查学习资料</label>
              <label><input type="checkbox" checked={draftLearningUpdates.notify_new} disabled={!draftLearningUpdates.enabled} onChange={(event) => changeLearningNotify(event.target.checked)} />发现新资料时在工作台提醒</label>
            </fieldset>
            <p id="learning-updates-hint">启用后，系统会从最近保存的有效岗位提取一个技术方向，定期检查 GitHub 公开仓库。只发送技术关键词，不发送简历或完整岗位文本。新资料提醒显示在<Link href="/">工作台</Link>，不会发送站外通知。</p>
            <p>你也可以继续在<Link href="/sources">学习资料</Link>手动查找、保存资料并管理成果引用。</p>
          </div>
        </div>
      </section>
      <section className="settings-section" aria-labelledby="display-heading">
        <h2 id="display-heading">显示</h2>
        <div className="settings-row"><label htmlFor="display-language">界面语言</label><div><select id="display-language" disabled aria-describedby="language-hint"><option>简体中文</option></select><p id="language-hint">当前提供简体中文界面。</p></div></div>
        <div className="settings-row"><label htmlFor="display-timezone">时区</label><div><select id="display-timezone" disabled={saving || loading} value={draft.timezone} onChange={(event) => change({ timezone: event.target.value as DisplayTimezone })}>{TIMEZONES.map((zone) => <option key={zone.value} value={zone.value}>{zone.label}</option>)}</select><p className="settings-preview">当前时间预览：{formatPreferenceTime(now, draft.timezone)}</p><p>保存后用于准备任务与成果列表的日期显示。</p></div></div>
      </section>
    </form> : null}
  </>;
}
