"use client";

import { useCallback, useEffect, useState } from "react";
import ExperienceFollowups from "../../../../components/research/experience-followups";
import { flushSync } from "react-dom";
import Link, { useTaskHistoryNavigation } from "../../../../components/research/task-history-link";
import { learningResourcesHref } from "../../../../components/sources/library-tabs";
import ReportView, { downloadReportMarkdown, evidenceForClaim } from "../../../../lib/report-view";
import type { ResearchReport } from "../../../../lib/research-api";
import { fetchResearchReport } from "../../../../lib/research-api";
import { normalizeTaskId } from "../../../../lib/task-session";
import TaskTabs from "../../../../components/research/task-tabs";
import Icon from "../../../../components/ui/icon";
import SideDrawer, { ConfirmDialog } from "../../../../components/ui/overlays";
import { ErrorNotice, LoadingRegion } from "../../../../components/ui/states";
import { Badge, Button, Card } from "../../../../components/ui/shadcn";
import ReportPlanAction from "../../../../components/report-plan-action";
import CitationSourcePreview from "../../../../components/research/citation-source-preview";
import PreviousReportLink from "../../../../components/research/previous-report-link";

const FLOW = "mx-auto grid w-full min-w-0 max-w-[1040px] gap-4 *:min-w-0";
const BACK_LINK = "inline-flex items-center gap-1 text-12 text-ink-muted no-underline hover:text-action";
const TECH_DETAILS = "mt-0 rounded-card border border-line bg-paper px-5 pt-4 pb-4 open:pb-5 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:text-ink-muted hover:[&>summary]:text-ink open:[&>summary]:mb-3 [&>dl]:mt-3";
const META_GRID = "grid grid-cols-[max-content_minmax(0,1fr)] gap-x-5 gap-y-1 items-baseline";
const META_DT = "text-12 text-ink-muted whitespace-nowrap";
const META_DD = "m-0 font-mono text-12 text-ink-secondary [overflow-wrap:anywhere]";

function failureMessage(error: unknown): string {
  if (error instanceof Error && "status" in error) {
    const status = (error as { status: number }).status;
    if (status === 404) return "任务或准备成果暂不可用。成果只在完成或部分完成时生成。";
    if (status === 409) return "准备成果尚未就绪，请稍后重新读取。";
    if (status === 403) return "请求未通过本地来源保护。";
    if (status >= 500) return "任务服务暂时不可用。";
  }
  return "网络连接暂时不可用。";
}

export default function ReportWorkspace({ taskId }: { taskId: string }) {
  const validId = normalizeTaskId(taskId);
  const { resultsHref } = useTaskHistoryNavigation();
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [openClaim, setOpenClaim] = useState<string | null>(null);
  const [exportFormat, setExportFormat] = useState<"markdown" | "print" | null>(null);

  function confirmExport() {
    if (!report || busy || !exportFormat) return;
    if (exportFormat === "print") {
      // Commit the close before the browser captures the printed document.
      flushSync(() => setExportFormat(null));
      window.print();
    } else {
      setExportFormat(null);
      downloadReportMarkdown(report);
    }
  }

  const load = useCallback(async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      setReport(await fetchResearchReport(id));
    } catch (reason) {
      setError(failureMessage(reason));
      setReport(null);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    if (!validId) {
      setBusy(false);
      setError("链接里的任务 ID 不完整或格式不对。");
      return;
    }
    void load(validId);
  }, [load, validId]);

  if (!validId) {
    return (
      <div className={FLOW}>
        <ErrorNotice title="准备成果链接无效">{error}</ErrorNotice>
        <Button variant="secondary" asChild><Link href="/research/history">回到准备任务</Link></Button>
      </div>
    );
  }

  const claim = report && openClaim ? report.body_json.claims.find((item) => item.id === openClaim) : null;
  const evidence = report && openClaim ? evidenceForClaim(report, openClaim) : [];

  return (
    <div className={FLOW}>
      <div className="flex min-w-0 items-end justify-between gap-6 border-b border-line">
        <TaskTabs taskId={validId} reportAvailable={Boolean(report)} className="mb-0 border-b-0" />
        <Link className={`${BACK_LINK} mb-2 flex-none`} href={resultsHref ?? `/research/${validId}`}>
          <Icon name="arrowLeft" size={14} />{resultsHref ? "返回我的成果" : "任务进展"}
        </Link>
      </div>

      {busy ? <LoadingRegion label="正在读取准备成果…" /> : null}
      {error ? (
        <ErrorNotice
          title="准备成果暂时无法读取"
          actions={<>
            <Button variant="secondary" size="sm" type="button" onClick={() => void load(validId)}>重新读取</Button>
            <Button variant="quiet" size="sm" asChild><Link href={`/research/${validId}`}>返回任务进展</Link></Button>
          </>}
        >
          {error} 本页不会生成替代内容。
        </ErrorNotice>
      ) : null}

      {report && !busy ? <ReportView report={report} onOpenEvidence={setOpenClaim} onExport={setExportFormat} preparationAction={<>
        <Button asChild><a href="#experience-followups-section">补充经历，生成新版</a></Button>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-13">
          <ReportPlanAction key={validId} taskId={validId} />
          <PreviousReportLink taskId={validId} report={report} />
          {report.role_id ? <Link className="text-ink-secondary no-underline hover:text-action" href={learningResourcesHref("/sources", report.role_id)}>岗位学习资料</Link> : null}
        </div>
      </>} /> : null}
      {report && !busy && validId ? <ExperienceFollowups key={validId} taskId={validId} report={report} /> : null}

      {report ? (
        <details className={TECH_DETAILS}>
          <summary>技术信息</summary>
          <dl className={META_GRID}>
            <div><dt className={META_DT}>任务 ID</dt><dd className={META_DD}>{validId}</dd></div>
            <div><dt className={META_DT}>结构版本</dt><dd className={META_DD}>{report.body_json.schema_version}</dd></div>
            <div><dt className={META_DT}>整理方式</dt><dd className={META_DD}>{report.body_json.adapter}</dd></div>
            <div><dt className={META_DT}>结论数</dt><dd className={META_DD}>{report.body_json.claims.length}</dd></div>
            <div><dt className={META_DT}>引用数</dt><dd className={META_DD}>{report.citations.length}</dd></div>
            <div><dt className={META_DT}>发布记录</dt><dd className={META_DD}>{report.publication ? "有" : "无"}</dd></div>
          </dl>
        </details>
      ) : null}

      <ConfirmDialog
        open={exportFormat !== null && Boolean(report) && !busy}
        title={exportFormat === "print" ? "打印准备成果" : "导出 Markdown"}
        confirmLabel={exportFormat === "print" ? "确认打印" : "确认导出"}
        onClose={() => setExportFormat(null)}
        onConfirm={confirmExport}
      >
        <p>这份成果可能包含个人经历、面试回答和资料摘录。确认后将按当前报告内容生成副本。</p>
      </ConfirmDialog>

      <SideDrawer
        open={Boolean(claim)}
        title={claim ? `相关资料 · ${evidence.length} 条` : "相关资料"}
        caption="查看与这条内容绑定的资料原文与保存版本"
        onClose={() => setOpenClaim(null)}
        labelledBy="evidence-title"
        footer={<Button variant="secondary" type="button" onClick={() => setOpenClaim(null)}>关闭</Button>}
      >
        {claim ? <p className="mb-4 rounded-control bg-surface-row px-3 py-3 text-12 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]">{claim.text}</p> : null}
        <ol className="m-0 flex list-none flex-col gap-3 p-0">
          {evidence.map(({ citation, locator, sameAsClaim }) => (
            <li key={`${citation.chunk_id}-${citation.ordinal}`} className="rounded-card border border-line bg-paper px-4 py-3">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="text-12 font-(--weight-section) text-ink">{sameAsClaim ? "原文出处" : "来源原文"}</span>
                {locator.filter((entry) => entry.label === "文件" || entry.label === "行").map((entry) => (
                  <span className="text-12 text-ink-muted" key={entry.label}>{entry.value}</span>
                ))}
              </div>
              {sameAsClaim ? null : <p className="mt-2 mb-0 text-12 leading-[1.65] whitespace-pre-wrap text-ink-secondary [overflow-wrap:anywhere]">{citation.quote}</p>}
              <CitationSourcePreview taskId={validId} chunkId={citation.chunk_id} />
              <dl className="mt-3 grid-cols-1! gap-0 *:grid *:grid-cols-[48px_minmax(0,1fr)] *:items-baseline *:gap-3 *:py-2 *:min-w-0 [&_dt]:text-12 [&_dt]:text-ink-muted [&_dt]:whitespace-nowrap [&_dd]:m-0 [&_dd]:font-mono [&_dd]:text-12 [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]">
                {locator.filter((entry) => entry.label !== "源码链接").map((entry) => (
                  <div key={entry.label}><dt>{entry.label}</dt><dd>{entry.value}</dd></div>
                ))}
                <div><dt>来源</dt><dd>{citation.source_id}</dd></div>
                <div><dt>版本</dt><dd>{citation.source_version_id}</dd></div>
              </dl>
              {(() => {
                const link = locator.find((entry) => entry.label === "源码链接");
                return link?.href ? (
                  <a className="inline-flex items-center gap-1 border-0 bg-none px-0 py-1 text-action text-12 font-semibold no-underline hover:text-action-hover hover:underline" href={link.href} target="_blank" rel="noopener noreferrer">
                    {link.value}<Icon name="external" size={12} />
                  </a>
                ) : <p className="m-0 text-12 text-ink-muted">没有可打开的原文链接</p>;
              })()}
            </li>
          ))}
        </ol>
      </SideDrawer>

    </div>
  );
}
