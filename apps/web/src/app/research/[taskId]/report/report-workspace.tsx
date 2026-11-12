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

  return <main className="page report-page">
    <Link className="back-link" href={`/research/${validId ?? taskId}`}>← 研究进展</Link>
    {loading && <p className="muted" role="status">正在读取报告…</p>}
    {!loading && error && <section className="report-state" aria-labelledby="report-error-heading">
      <h1 id="report-error-heading">报告暂时无法打开</h1>
      <p role="alert">{error}</p>
      <div className="actions">
        {validId && <button type="button" onClick={() => setAttempt((value) => value + 1)}>重试读取</button>}
        <Link href={`/research/${validId ?? taskId}`}>查看研究进展</Link>
      </div>
    </section>}
    {report && <ReportView report={report} />}
    {report && <details className="disclosure report-technical">
      <summary>技术信息</summary>
      <dl className="meta-grid"><dt>任务 ID</dt><dd>{taskId}</dd></dl>
    </details>}
  </main>;
}
