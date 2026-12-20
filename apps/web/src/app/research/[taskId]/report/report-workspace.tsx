"use client";

import { useCallback, useEffect, useState } from "react";
import ExperienceFollowups from "../../../../components/research/experience-followups";
import { flushSync } from "react-dom";
import Link from "../../../../components/research/task-history-link";
import { downloadReportMarkdown, evidenceForClaim } from "../../../../lib/report-view";
import type { ResearchReport } from "../../../../lib/research-api";
import { fetchResearchReport, fetchResearchStatus } from "../../../../lib/research-api";
import type { ResearchStatus } from "../../../../lib/research-api";
import { fetchTaskCatalog, type CatalogItem } from "../../../../lib/task-catalog";
import { goalSubject } from "../../../../lib/goal-label";
import { normalizeTaskId } from "../../../../lib/task-session";
import Icon from "../../../../components/ui/icon";
import PageHeader from "../../../../components/ui/page-header";
import SideDrawer, { ConfirmDialog } from "../../../../components/ui/overlays";
import { ErrorNotice, LoadingRegion } from "../../../../components/ui/states";
import { Badge, Button } from "../../../../components/ui/shadcn";
import ReportPlanAction from "../../../../components/report-plan-action";
import CitationSourcePreview from "../../../../components/research/citation-source-preview";
import PreviousReportLink from "../../../../components/research/previous-report-link";
import ReportDetailShell from "../../../../components/research/report-detail-shell";

const FLOW = "mx-auto grid w-full min-w-0 max-w-[1120px] gap-5 *:min-w-0";
function failureMessage(error: unknown): string {
  if (error instanceof Error && "status" in error) {
    const status = (error as { status: number }).status;
    if (status === 404) return "这项任务还没有生成报告。";
    if (status === 409) return "报告尚未就绪，请稍后重新读取。";
    if (status === 403) return "请求未通过本地来源保护。";
    if (status >= 500) return "任务服务暂时不可用。";
  }
  return "网络连接暂时不可用。";
}

function pendingMessage(status: ResearchStatus | null): { title: string; detail: string; actionHref: string; actionLabel: string } {
  if (!status) return { title: "报告还没有生成", detail: "报告在准备完成或部分完成后生成，可到进度页查看当前状态。", actionHref: "", actionLabel: "查看进度" };
  if (status.status === "waiting_user") {
    return { title: "这项准备还在等你处理", detail: "补充经历或确认方案后才会继续准备，报告会在完成时生成。", actionHref: "/plan", actionLabel: "去处理方案" };
  }
  if (["failed", "cancelled", "reconciling", "retry_wait"].includes(status.status)) {
    return { title: "这次准备没有生成报告", detail: "可查看中断原因，决定是否重新执行。", actionHref: "/recovery", actionLabel: "查看中断原因" };
  }
  if (status.status === "paused") {
    return { title: "任务已暂停", detail: "恢复执行后，报告会在完成时生成。", actionHref: "/recovery", actionLabel: "去恢复任务" };
  }
  return { title: "报告还没有生成", detail: "准备还在进行中，完成后报告会出现在这里。", actionHref: "", actionLabel: "查看进度" };
}

export default function ReportWorkspace({ taskId }: { taskId: string }) {
  const validId = normalizeTaskId(taskId);
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [taskStatus, setTaskStatus] = useState<ResearchStatus | null>(null);
  const [busy, setBusy] = useState(true);
  const [meta, setMeta] = useState<CatalogItem | null>(null);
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
    setMeta(null);
    try {
      setReport(await fetchResearchReport(id));
      setTaskStatus(null);
    } catch (reason) {
      setError(failureMessage(reason));
      setReport(null);
      try { setTaskStatus(await fetchResearchStatus(id)); } catch { setTaskStatus(null); }
    } finally {
      setBusy(false);
    }
  }, []);

  /* 岗位名、公司、状态与完成时间不在报告接口里，取自任务列表同一行。
     读不到就退回报告自己的目标句，不因为它拖垮报告正文。 */
  useEffect(() => {
    if (!validId) return;
    let active = true;
    void fetchTaskCatalog({ limit: 100 })
      .then((page) => {
        if (!active) return;
        setMeta(page.items.find((item) => item.task_id === validId) ?? null);
      })
      .catch(() => { if (active) setMeta(null); });
    return () => { active = false; };
  }, [validId]);

  useEffect(() => {
    if (!validId) {
      setBusy(false);
      setError("链接里的任务编号不完整。请从面试准备列表重新打开这项任务。");
      return;
    }
    void load(validId);
  }, [load, validId]);

  if (!validId) {
    return (
      <div className={FLOW}>
        <PageHeader title="面试报告" />
        <ErrorNotice title="这个链接打不开">{error}</ErrorNotice>
        <Button variant="secondary" asChild><Link href="/research/history">回到面试准备</Link></Button>
      </div>
    );
  }

  const claim = report && openClaim ? report.body_json.claims.find((item) => item.id === openClaim) : null;
  const evidence = report && openClaim ? evidenceForClaim(report, openClaim) : [];
  const preparation = report?.body_json.preparation;
  const title = meta?.role_title?.trim() || (report ? goalSubject(report.body_json.goal) : "");
  const company = meta?.role_company?.trim() || null;
  const updatedAt = meta?.completed_at ?? meta?.updated_at ?? null;
  const partial = meta?.status === "partial";

  return (
    <div className={FLOW}>
      {busy ? <LoadingRegion label="正在读取报告…" /> : null}
      {error && taskStatus ? (() => {
        const pending = pendingMessage(taskStatus);
        return (
          <section className="mx-auto w-full max-w-[52ch] rounded-card bg-paper px-6 py-10 text-center" aria-label="报告尚未生成">
            <h1 className="m-0 text-ink text-28 font-(--weight-title) leading-[1.15] tracking-[-0.025em]">{pending.title}</h1>
            <p className="m-0 mt-2 text-13 leading-[1.7] text-ink-secondary">{pending.detail}</p>
            <div className="mt-5 flex flex-wrap items-center justify-center gap-2">
              <Button asChild><Link href={`/research/${validId}${pending.actionHref}`}>{pending.actionLabel}</Link></Button>
              <Button variant="secondary" type="button" onClick={() => void load(validId)}>重新读取</Button>
            </div>
          </section>
        );
      })() : null}
      {error && !taskStatus ? (
        <ErrorNotice
          title="报告暂时无法读取"
          actions={<>
            <Button variant="secondary" size="sm" type="button" onClick={() => void load(validId)}>重新读取</Button>
            <Button variant="quiet" size="sm" asChild><Link href={`/research/${validId}`}>返回进度</Link></Button>
          </>}
        >
          {error} 本页不会生成替代内容。
        </ErrorNotice>
      ) : null}

      {report && !busy && preparation ? (
        <ReportDetailShell
          report={report}
          taskId={validId}
          title={title}
          company={company}
          updatedAt={updatedAt}
          partial={partial}
          recoveryHref={`/research/${validId}/recovery`}
          actions={(onImported) => (
            <>
              <ReportPlanAction key={validId} taskId={validId} compact onImported={onImported} />
              <PreviousReportLink taskId={validId} report={report} />
              <Button variant="secondary" size="sm" type="button" onClick={() => setExportFormat("markdown")}>导出</Button>
              <Button variant="secondary" size="sm" type="button" onClick={() => setExportFormat("print")}>打印</Button>
            </>
          )}
        />
      ) : null}
      {report && !busy && preparation && report.body_json.claims.length ? (
        <section className="min-w-0 rounded-card bg-paper px-6 py-5" aria-labelledby="report-claims-heading">
          <h2 id="report-claims-heading" className="m-0 text-17 font-(--weight-section) text-ink">资料与引用</h2>
          <ul className="m-0 mt-3 flex list-none flex-col gap-2 p-0">
            {report.body_json.claims.map((item, index) => (
              <li key={item.id} className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <span className="min-w-0 text-13 leading-[1.65] text-ink-secondary [overflow-wrap:anywhere]">
                  <span className="mr-2 tabular-nums text-12 text-ink-muted">{String(index + 1).padStart(2, "0")}</span>
                  {item.text}
                </span>
                <button
                  type="button"
                  className="border-0 bg-none px-0 py-1 text-12 font-semibold text-action-text hover:text-action-hover hover:underline"
                  onClick={() => setOpenClaim(item.id)}
                >
                  查看引用出处（{evidenceForClaim(report, item.id).length}）
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {report && !busy && validId ? <ExperienceFollowups key={validId} taskId={validId} report={report} /> : null}

      <ConfirmDialog
        open={exportFormat !== null && Boolean(report) && !busy}
        title={exportFormat === "print" ? "打印报告" : "导出 Markdown"}
        confirmLabel={exportFormat === "print" ? "确认打印" : "确认导出"}
        onClose={() => setExportFormat(null)}
        onConfirm={confirmExport}
      >
        <p>这份报告可能包含个人经历、面试回答和资料摘录。确认后将按当前报告内容生成副本。</p>
      </ConfirmDialog>

      <SideDrawer
        open={Boolean(claim)}
        title={claim ? `相关资料 · ${evidence.length} 条` : "相关资料"}
        caption="查看与这条内容绑定的资料原文"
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
                {locator.filter((entry) => entry.label !== "源码链接" && entry.label !== "来源" && entry.label !== "版本").map((entry) => (
                  <div key={entry.label}><dt>{entry.label}</dt><dd>{entry.value}</dd></div>
                ))}
              </dl>
              {(() => {
                const link = locator.find((entry) => entry.label === "源码链接");
                return link?.href ? (
                  <a className="inline-flex items-center gap-1 border-0 bg-none px-0 py-1 text-action-text text-12 font-semibold no-underline hover:text-action-hover hover:underline" href={link.href} target="_blank" rel="noopener noreferrer">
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
