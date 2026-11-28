"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchDiagnosticSessions, type DiagnosticList } from "../../lib/diagnostic-api";

const labels = { draft: "待审阅", reviewed: "已审阅，待确认", confirmed: "已确认，待执行", executed: "诊断完成" };

export default function DiagnosticsPage() {
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<DiagnosticList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [pageNotice, setPageNotice] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setData(null); setError(false);
    setLoading(true);
    fetchDiagnosticSessions(offset).then(value => { if (active) setData(value); }).catch(() => { if (active) setError(true); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [offset, attempt]);
  useEffect(() => {
    if (data && offset > 0 && data.items.length === 0) {
      setPageNotice(true);
      setOffset(n => Math.max(0, n - 50));
    }
  }, [data, offset]);
  return <div className="diagnostic-page">
    <header className="page-head"><div><p className="page-eyebrow">目标岗位</p><h1 className="page-title">岗位匹配诊断</h1>
      <p className="page-subtitle">审阅岗位要求与个人经历的匹配情况，查看待处理和已完成的诊断。</p>
      </div>
      <Link className="btn btn-primary" href="/diagnostics/new">分析一个岗位</Link></header>
    {error ? <div className="notice" role="alert"><p>无法读取诊断记录，请检查诊断服务后重试。</p><button className="btn btn-secondary" onClick={() => setAttempt(n => n + 1)}>重试</button></div> :
      !data ? <p role="status">正在读取诊断记录…</p> :
      data.items.length === 0 ? <p className="notice">还没有诊断记录。添加一个目标岗位即可开始。</p> :
      <div>{data.items.map(item => <section className="section" key={item.session_id}>
        <h2><Link href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.title}</Link></h2>
        <p>{labels[item.state]} · 更新于 <time dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString("zh-CN")}</time></p>
        <Link href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.state === "executed" ? "查看结果" : "继续诊断"}</Link>
      </section>)}</div>}
    {pageNotice && <p className="notice" role="status">记录列表已更新，已返回最近的可用页面。</p>}
    {data && (offset > 0 || data.has_more) && <div className="row">
      {offset > 0 && <button className="btn btn-secondary" disabled={loading} onClick={() => setOffset(n => Math.max(0, n - 50))}>上一页</button>}
      {data.has_more && offset < 10000 && <button className="btn btn-secondary" disabled={loading} onClick={() => setOffset(n => n + 50)}>下一页</button>}
      {data.has_more && offset >= 10000 && <p>已到达记录浏览上限，较早的记录暂不可查看。</p>}
    </div>}
  </div>;
}
