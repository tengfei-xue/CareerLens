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
import ReportPlanAction from "../../../../components/report-plan-action";
import CitationSourcePreview from "../../../../components/research/citation-source-preview";
import PreviousReportLink from "../../../../components/research/previous-report-link";
import "../../research-flow.css";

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
      <div className="research-flow">
        <ErrorNotice title="准备成果链接无效">{error}</ErrorNotice>
        <Link className="btn btn-secondary" href="/research/history">回到准备任务</Link>
      </div>
    );
  }

  const claim = report && openClaim ? report.body_json.claims.find((item) => item.id === openClaim) : null;
  const evidence = report && openClaim ? evidenceForClaim(report, openClaim) : [];

  return (
    <div className="research-flow">
      <Link className="back-link" href={resultsHref ?? `/research/${validId}`}>
        <Icon name="arrowLeft" size={14} />{resultsHref ? "返回我的成果" : "任务进展"}
      </Link>
      <TaskTabs taskId={validId} reportAvailable={Boolean(report)} />

      {busy ? <LoadingRegion label="正在读取准备成果…" /> : null}
      {error ? (
        <ErrorNotice
          title="准备成果暂时无法读取"
          actions={<>
            <button className="btn btn-secondary btn-sm" type="button" onClick={() => void load(validId)}>重新读取</button>
            <Link className="btn btn-quiet btn-sm" href={`/research/${validId}`}>返回任务进展</Link>
          </>}
        >
          {error} 本页不会生成替代内容。
        </ErrorNotice>
      ) : null}

      {report && !busy ? <ReportView report={report} onOpenEvidence={setOpenClaim} onExport={setExportFormat} preparationAction={<>
        <a className="btn btn-primary" href="#experience-followups-section">补充经历，生成新版</a>
        <PreviousReportLink taskId={validId} report={report} />
        <ReportPlanAction key={validId} taskId={validId} />
        {report.role_id ? <Link className="btn btn-secondary" href={learningResourcesHref("/sources", report.role_id)}>查看岗位学习资料</Link> : null}
      </>} /> : null}
      {report && !busy && validId ? <ExperienceFollowups key={validId} taskId={validId} report={report} /> : null}

      {report ? (
        <details className="disclosure plan-details">
          <summary>技术信息</summary>
          <dl className="meta-grid">
            <div><dt>任务 ID</dt><dd>{validId}</dd></div>
            <div><dt>结构版本</dt><dd>{report.body_json.schema_version}</dd></div>
            <div><dt>整理方式</dt><dd>{report.body_json.adapter}</dd></div>
            <div><dt>结论数</dt><dd>{report.body_json.claims.length}</dd></div>
            <div><dt>引用数</dt><dd>{report.citations.length}</dd></div>
            <div><dt>发布记录</dt><dd>{report.publication ? "有" : "无"}</dd></div>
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
        footer={<button className="btn btn-secondary" type="button" onClick={() => setOpenClaim(null)}>关闭</button>}
      >
        {claim ? <p className="evidence-claim-text">{claim.text}</p> : null}
        <ol className="evidence-list">
          {evidence.map(({ citation, locator, sameAsClaim }) => (
            <li key={`${citation.chunk_id}-${citation.ordinal}`} className="panel evidence-item">
              <div className="evidence-head">
                <span className="evidence-label">{sameAsClaim ? "原文出处" : "来源原文"}</span>
                {locator.filter((entry) => entry.label === "文件" || entry.label === "行").map((entry) => (
                  <span className="tiny muted" key={entry.label}>{entry.value}</span>
                ))}
              </div>
              {sameAsClaim ? null : <p className="evidence-quote">{citation.quote}</p>}
              <CitationSourcePreview taskId={validId} chunkId={citation.chunk_id} />
              <dl className="meta-grid">
                {locator.filter((entry) => entry.label !== "源码链接").map((entry) => (
                  <div key={entry.label}><dt>{entry.label}</dt><dd>{entry.value}</dd></div>
                ))}
                <div><dt>来源</dt><dd>{citation.source_id}</dd></div>
                <div><dt>版本</dt><dd>{citation.source_version_id}</dd></div>
              </dl>
              {(() => {
                const link = locator.find((entry) => entry.label === "源码链接");
                return link?.href ? (
                  <a className="link-action" href={link.href} target="_blank" rel="noopener noreferrer">
                    {link.value}<Icon name="external" size={12} />
                  </a>
                ) : <p className="tiny muted">没有可打开的原文链接</p>;
              })()}
            </li>
          ))}
        </ol>
      </SideDrawer>

    </div>
  );
}
