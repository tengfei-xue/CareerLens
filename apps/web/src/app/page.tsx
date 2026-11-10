import Link from "next/link";

export default function DeskPage() {
  return <main className="desk-page">
    <section className="desk-hero" aria-labelledby="desk-title">
      <p className="eyebrow">Career Intelligence / 本地工作区</p>
      <h1 id="desk-title">把求职研究做成<br />可复核的证据工作。</h1>
      <p className="desk-lead">不是生成一段看起来合理的建议，而是把岗位原文、个人事实、公开来源、结论与引用放在同一条可追溯的路径上。</p>
      <div className="desk-actions">
        <Link className="desk-primary" href="/research/new">开始新的研究</Link>
        <Link className="desk-secondary" href="/memory">管理背景资料</Link>
      </div>
    </section>

    <section className="desk-system" aria-labelledby="desk-paths-title">
      <div className="section-heading"><div><p className="eyebrow">入口</p><h2 id="desk-paths-title">两种创建路径，同一套证据链</h2></div></div>
      <div className="desk-paths">
        <article>
          <p className="desk-path-index">路径 A</p>
          <h3>先审阅计划，再确认执行</h3>
          <p>填写个人事实、岗位原文和固定来源，生成待确认计划。你可以修订当前版本，查看版本记录，最后明确确认当前 revision 与 digest。拒绝不会派发研究。</p>
          <Link href="/research/new">从资料与岗位开始</Link>
        </article>
        <article>
          <p className="desk-path-index">路径 B</p>
          <h3>目标与来源，直接进入队列</h3>
          <p>只填写研究目标和 1–3 个固定 commit 的公开 Markdown 来源。任务立即排队，不生成计划、不进入计划审阅，也不要求额外确认。</p>
          <Link href="/research/new#goal">直接创建研究目标</Link>
        </article>
      </div>
    </section>

    <section className="desk-recover" aria-labelledby="desk-recover-title">
      <div>
        <p className="eyebrow">已有任务</p>
        <h2 id="desk-recover-title">用任务 ID 回到运行页</h2>
        <p>本工作区不提供任务历史列表、报告中心、搜索或指标看板；这些能力尚未实现。已有任务通过任务 ID 读取，不会创建或改写任务。</p>
      </div>
      <Link className="desk-secondary" href="/research/new#recover">按任务 ID 恢复</Link>
    </section>

    <footer className="footnote">本地受控研究 · 不模拟历史、进度或成功；状态与报告只读取已持久化记录。</footer>
  </main>;
}
