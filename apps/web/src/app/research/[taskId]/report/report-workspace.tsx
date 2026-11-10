"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ReportView from "../../../../lib/report-view";
import { ApiError, fetchResearchReport, type ResearchReport } from "../../../../lib/research-api";
import { normalizeTaskId } from "../../../../lib/task-session";

function failureMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "报告尚未生成，或该任务当前不可用。";
    if (error.status === 422) return "报告请求无效，请检查任务链接。";
    if (error.status === 403) return "请求未通过本地来源保护，请从本地工作台打开。";
    if (error.status >= 500) return "研究服务暂时不可用；报告读取没有写入或重放副作用。";
  }
  return "网络连接暂时不可用；请稍后重试读取报告。";
}

export default function ReportWorkspace({ taskId }: { taskId: string }) {
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const validId = normalizeTaskId(taskId);

  const load = useCallback((id: string) => {
    setLoading(true);
    setError(null);
    void fetchResearchReport(id)
      .then((value) => {
        setReport(value);
        setLoading(false);
      })
      .catch((reason) => {
        setReport(null);
        setError(failureMessage(reason));
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    if (!validId) {
      setLoading(false);
      setError("任务链接无效；报告读取没有创建新任务。");
      return;
    }
    load(validId);
  }, [attempt, load, validId]);

  const claims = report?.body_json.claims.length ?? 0;
  const citations = report?.citations.length ?? 0;
  const unknowns = report?.body_json.unknowns.length ?? 0;
  return <main className="report-page">
    <header className="topbar report-topbar">
      <span className="brand">CR / 研究报告</span>
      <Link href={`/research/${validId ?? taskId}`}>返回任务</Link>
    </header>

    <section className="report-masthead" aria-labelledby="report-page-title">
      <p className="eyebrow">研究报告 / 已持久化</p>
      <div className="report-masthead-row">
        <div>
          <h1 id="report-page-title">证据与结论</h1>
          <p className="report-lead">只呈现已持久化返回的结论、引用与未知项；不补写推断，不改变原文证据。</p>
        </div>
        {report && <dl className="report-counts" aria-label="报告规模">
          <div><dt>结论</dt><dd>{claims}</dd></div>
          <div><dt>引用</dt><dd>{citations}</dd></div>
          <div><dt>未知</dt><dd>{unknowns}</dd></div>
        </dl>}
      </div>
      <details className="report-technical">
        <summary>技术信息</summary>
        <dl className="task-meta"><div><dt>任务 ID</dt><dd>{taskId}</dd></div></dl>
      </details>
    </section>

    {loading && <p className="report-state" role="status">正在读取已持久化报告…</p>}
    {!loading && error && <section className="report-state report-state-error" aria-labelledby="report-error-heading">
      <h2 id="report-error-heading">报告暂不可读</h2>
      <p role="alert">{error}</p>
      <div className="plan-actions">
        {validId && <button type="button" onClick={() => setAttempt((value) => value + 1)}>重试读取</button>}
        <Link className="text-button" href="/">返回创建工作台</Link>
      </div>
    </section>}
    {report && <>
      <div className="report-toolbar">
        <button type="button" className="secondary" onClick={() => window.print()}>打印报告</button>
      </div>
      <div className="report-canvas"><ReportView report={report} /></div>
    </>}
    <footer className="footnote">报告来自当前任务已持久化的研究结果；未知项与引用定位保持原样。</footer>
  </main>;
}
