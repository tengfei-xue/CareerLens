"use client";

import { useEffect, useState } from "react";

export default function Home() {
  const [status, setStatus] = useState("正在连接…");
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/health", { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        const result = await response.json();
        setStatus(response.ok && result.status === "ready" ? "连接正常" : "服务尚未就绪");
      })
      .catch(() => { if (!controller.signal.aborted) setStatus("暂时无法连接"); });
    return () => controller.abort();
  }, []);
  return <main>
    <p className="brand">CR / PERSONAL AGENT</p>
    <h1>为下一步，做好准备。</h1>
    <p className="intro">将岗位、经历与研究材料联系起来，逐步形成有据可查的求职准备计划。</p>
    <section aria-label="工作区状态">
      <span className="label">本地工作区</span>
      <p role="status">{status}</p>
      <p className="muted">当前正在建立基础环境，研究功能将在后续阶段开放。</p>
    </section>
  </main>;
}
