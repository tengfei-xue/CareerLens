"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ReportView, { evidenceForClaim } from "../../../../lib/report-view";
import type { ResearchReport } from "../../../../lib/research-api";
import { fetchResearchReport } from "../../../../lib/research-api";
import { normalizeTaskId } from "../../../../lib/task-session";
import TaskTabs from "../../../../components/research/task-tabs";
import Icon from "../../../../components/ui/icon";
import SideDrawer from "../../../../components/ui/overlays";
import { ErrorNotice, LoadingRegion } from "../../../../components/ui/states";
import { Panel } from "../../../../components/ui/page-header";

function failureMessage(error: unknown): string {
  if (error instanceof Error && "status" in error) {
    const status = (error as { status: number }).status;
    if (status === 404) return "任务或报告暂不可用。报告只在完成或部分完成时生成。";
    if (status === 409) return "报告尚未就绪，请稍后重新读取。";
    if (status === 403) return "请求未通过本地来源保护。";
    if (status >= 500) return "研究服务暂时不可用。";
  }
  return "网络连接暂时不可用。";
}

export default function ReportWorkspace({ taskId }: { taskId: string }) {
  const validId = normalizeTaskId(taskId);
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [openClaim, setOpenClaim] = useState<string | null>(null);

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
      <>
        <ErrorNotice title="报告链接无效">{error}</ErrorNotice>
        <Link className="btn btn-secondary" href="/research/history">回到研究历史</Link>
      </>
    );
  }

  const claim = report && openClaim ? report.body_json.claims.find((item) => item.id === openClaim) : null;
  const evidence = report && openClaim ? evidenceForClaim(report, openClaim) : [];

  return (
    <>
      <Link className="back-link" href={`/research/${validId}`}><Icon name="arrowLeft" size={14} />研究进展</Link>
      <TaskTabs taskId={validId} />

      {busy ? <LoadingRegion label="正在读取报告与引用…" /> : null}
      {error ? (
        <ErrorNotice
          title="报告暂时无法读取"
          actions={<>
            <button className="btn btn-secondary btn-sm" type="button" onClick={() => void load(validId)}>重新读取</button>
            <Link className="btn btn-quiet btn-sm" href={`/research/${validId}`}>返回研究进展</Link>
          </>}
        >
          {error} 本页不会生成替代内容。
        </ErrorNotice>
      ) : null}

      {report && !busy ? <ReportView report={report} onOpenEvidence={setOpenClaim} /> : null}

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

      <SideDrawer
        open={Boolean(claim)}
        title={claim ? `结论证据 · ${evidence.length} 条` : "结论证据"}
        caption="引用只来自与该结论绑定、且 chunk 一致的来源片段"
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
                ) : null;
              })()}
            </li>
          ))}
        </ol>
      </SideDrawer>

      <Panel title="引用边界" caption="当前后端的报告契约">
        <ul className="rule-list">
          <li><span className="tag tag-strong">只引用</span>结论文本与引用片段必须来自同一来源版本。</li>
          <li><span className="tag tag-strong">不推断</span>没有证据的部分进入“尚未确认”，不会被改写为结论。</li>
          <li><span className="tag tag-strong">可导出</span>Markdown 导出包含结论、引用与发布记录。</li>
          <li><span className="tag tag-strong">不可编辑</span>报告是只读发布结果，不能在前端修改。</li>
        </ul>
      </Panel>
    </>
  );
}
