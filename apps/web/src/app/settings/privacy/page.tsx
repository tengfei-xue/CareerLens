"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button } from "../../../components/ui/shadcn/button";
import { Surface, SurfaceHead } from "../../../components/ui/page-header";
import SettingsSection from "../../../components/settings/settings-section";
import { ConfirmDialog } from "../../../components/ui/overlays";
import { clearLocalData, inspectLocalData, LOCAL_DATA_GROUPS, type LocalDataGroup } from "../../../lib/privacy-storage";
import { personalExportErrorMessage, requestPersonalExport, savePersonalExport } from "../../../lib/privacy-api";
import { API_CREDENTIALS } from "../../../lib/api-credentials";
import DeletionPreview from "../../../components/settings/deletion-preview";
import PrivacyAuthorizationList from "../../../components/settings/privacy-authorization-list";

const oidc = API_CREDENTIALS === "include";

const SECTION = "py-0";
const DATA_USE = "m-0 grid gap-4 [&>div]:grid [&>div]:grid-cols-[minmax(0,220px)_minmax(0,1fr)] [&>div]:gap-x-6 [&>div]:gap-y-2 max-[720px]:[&_>div]:grid-cols-[minmax(0,1fr)] max-[720px]:[&_>div]:gap-y-1 [&_dt]:text-14 [&_dt]:font-(--weight-control) [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:text-13 [&_dd]:leading-(--line-prose) [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]";
const CLEAN_RESULT = "text-13 leading-(--line-prose) text-success [overflow-wrap:anywhere] [&_strong]:mb-1 [&_strong]:block [&_strong]:font-(--weight-section) [&_code]:text-12 [&_code]:[overflow-wrap:anywhere] [&_p]:mt-1 [&_p:first-child]:mt-0";
const LOCAL_ROW = "flex flex-wrap items-center justify-between gap-3 border-b border-line-quiet py-3 text-13 max-[720px]:gap-2 [&>span]:tabular-nums";
const DETAILS = "min-w-0 border-t border-line-quiet";
const DETAILS_SUMMARY = "flex min-w-0 cursor-pointer items-baseline justify-between gap-x-6 gap-y-1 py-3 marker:content-[''] [&::-webkit-details-marker]:hidden";
const DETAILS_BODY = "grid min-w-0 gap-3 pb-4 [&>*]:min-w-0";
const PROSE = "m-0 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary";
const LINK_ACTION = "border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold cursor-pointer hover:text-action-hover hover:underline hover:underline-offset-3 disabled:opacity-52 max-md:min-h-(--touch-min) max-md:inline-flex max-md:items-center";
const NOTICE_ERROR = "block my-4 py-3 px-4 rounded-control bg-danger-tint text-(--color-notice-danger-ink) text-13 leading-normal";

export default function PrivacyPage() {
  const [data, setData] = useState<ReturnType<typeof inspectLocalData> | null>(null);
  const [target, setTarget] = useState<LocalDataGroup | "all" | null>(null);
  const [notice, setNotice] = useState("");
  const [failed, setFailed] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportNotice, setExportNotice] = useState("");
  const [exportFailed, setExportFailed] = useState(false);
  const exportRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    setData(inspectLocalData());
    return () => { exportRequest.current?.abort(); };
  }, []);

  async function exportData() {
    if (exportRequest.current) return;
    const controller = new AbortController();
    exportRequest.current = controller;
    setExporting(true); setExportFailed(false); setExportNotice("正在生成个人数据文件，请稍候…");
    try {
      const file = await requestPersonalExport(controller.signal);
      if (controller.signal.aborted) return;
      savePersonalExport(file);
      setExportNotice("已向浏览器发送下载，请检查下载列表中的 cr-personal-data.json。文件包含个人信息，请妥善保管。");
    } catch (cause) {
      if (!controller.signal.aborted) {
        setExportFailed(true); setExportNotice(personalExportErrorMessage(cause));
      }
    } finally {
      exportRequest.current = null;
      if (!controller.signal.aborted) setExporting(false);
    }
  }

  function clear() {
    if (!target) return;
    const complete = clearLocalData(target);
    setData(inspectLocalData()); setFailed(!complete); setTarget(null);
    setNotice(complete ? "已清理所选浏览器记录，服务端数据仍保留。" : "部分浏览器记录未能清理。请检查浏览器存储权限后重试；服务端数据不受影响。");
  }
  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
      <SettingsSection />
      <Surface labelledBy="export-heading">
        <SurfaceHead id="export-heading" title="导出个人数据"
          note="JSON · 含个人信息"
          action={<Button disabled={exporting} aria-busy={exporting} aria-describedby="export-description" onClick={exportData}>{exporting ? "正在生成…" : exportFailed ? "重试导出" : "导出个人数据"}</Button>} />
        {exportNotice ? <p className={(exportFailed ? NOTICE_ERROR : CLEAN_RESULT) + " m-0 mt-3"} role={exportFailed ? "alert" : "status"} aria-live={exportFailed ? "assertive" : "polite"}>{exportNotice}</p> : null}
        <details className={DETAILS + " mt-3"}>
          <summary className={DETAILS_SUMMARY}>
            <span className="text-13 font-(--weight-section) leading-[1.35] text-ink">导出内容范围</span>
            <span className="text-12 text-ink-muted">JSON · 含个人信息</span>
          </summary>
          <div className={DETAILS_BODY}>
            <p id="export-description" className={PROSE}>包含简历与经历、岗位历史、每日练习、收藏、任务、已发布报告、引用、经历库、使用偏好及已有授权和用量记录。</p>
            <p className={PROSE}>不含原始简历文件、共享资料原文件、未发布报告或浏览器记录。</p>
            <p className="m-0 mt-3"><Link href="/results">逐份导出报告</Link></p>
          </div>
        </details>
      </Surface>
      <Surface labelledBy="data-use-heading">
        <SurfaceHead id="data-use-heading" title="你的资料如何使用" />
        <section className={SECTION}>
          <dl className={DATA_USE}>
            <div><dt>简历经历与目标岗位</dt><dd>你保存的内容会存入服务端，用于岗位对照和准备。更新会保留历史版本。</dd></div>
            <div><dt>面试准备与报告</dt><dd>任务输入、进展、报告和引用保存在服务端。本次准备会使用创建时的背景与岗位快照。</dd></div>
            <div><dt>资料与使用偏好</dt><dd>收藏、笔记和已保存偏好保存在服务端。移除收藏会将其从列表隐藏，原记录仍保留。</dd></div>
          </dl>
        </section>
      </Surface>
      <Surface labelledBy="processing-heading">
        <SurfaceHead id="processing-heading" title="授权记录" />
        <section className={SECTION}>
          <PrivacyAuthorizationList />
          <p className="m-0 mt-4"><Link href="/research/history">查看面试准备 →</Link></p>
        </section>
      </Surface>
      <Surface labelledBy="local-heading">
        <SurfaceHead id="local-heading" title="清理本浏览器记录" />
        <section className={SECTION}>
          <p className={PROSE}>仅清理此浏览器的旧版草稿、清单和访问记录。其他设备、其他标签页的会话记录及服务端数据不受影响。</p>
          <div className="my-4">
            {LOCAL_DATA_GROUPS.map((group) => <div className={LOCAL_ROW} key={group.id}>
              <strong>{group.label}</strong><span>{!data ? "正在读取…" : data[group.id] === "present" ? "有本地记录" : data[group.id] === "empty" ? "暂无记录" : "未能读取"}</span>
              <button type="button" className={LINK_ACTION + " " + (data && data[group.id] === "present" ? "text-danger hover:text-danger" : "text-ink-muted opacity-60")} disabled={!data || data[group.id] === "empty"} aria-label={"清理" + group.label} onClick={() => setTarget(group.id)}>清理</button>
            </div>)}
          </div>
          <Button variant="destructive" type="button" disabled={!data || Object.values(data).every((state) => state === "empty")} onClick={() => setTarget("all")}>清理上述全部记录</Button>
          {notice ? <p className={(failed ? NOTICE_ERROR + " m-0" : CLEAN_RESULT)} role={failed ? "alert" : "status"}>{notice}</p> : null}
        </section>
      </Surface>
      <Surface labelledBy="deletion-heading">
        <DeletionPreview />
      </Surface>
      <footer className="pt-4">
        <p className="m-0 max-w-[70ch] text-12 leading-(--line-prose) text-ink-muted">{oidc ? "当前已通过账户登录，数据与操作范围限于该账户可访问的当前工作区。请妥善保管登录凭据，并在共享设备使用后退出登录。" : "当前使用本机工作区身份，尚未接入独立账号登录。请妥善保管运行此服务的设备。"}</p>
      </footer>
      <ConfirmDialog open={target !== null} title={target === "all" ? "清理上述全部浏览器记录？" : "清理" + (LOCAL_DATA_GROUPS.find((group) => group.id === target)?.label ?? "浏览器记录") + "？"} confirmLabel="确认清理" danger onClose={() => setTarget(null)} onConfirm={clear}>
        <p>本浏览器中的所选记录将被移除，未保存的旧版草稿无法恢复。服务端简历与经历、目标岗位、面试准备、报告和已保存偏好仍会保留。</p>
      </ConfirmDialog>
    </div>
  );
}
