"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { CapabilityGap } from "../../components/ui/status";
import { SearchInput } from "../../components/ui/toolbar";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { fetchResearchReport } from "../../lib/research-api";
import { evidenceForClaim } from "../../lib/report-view";
import { readLedger } from "../../lib/task-ledger";

type SourceRow = {
  key: string;
  file: string;
  commit: string | null;
  link: string | null;
  chunks: number;
  tasks: Array<{ taskId: string; goal: string }>;
  claimIndexes: number[];
};

export default function SourcesLibraryPage() {
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [scanned, setScanned] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const load = useCallback(async () => {
    const entries = readLedger().slice(0, 12);
    setScanned(entries.length);
    if (!entries.length) {
      setRows([]);
      return;
    }
    const results = await Promise.allSettled(entries.map((entry) => fetchResearchReport(entry.taskId)));
    const groups = new Map<string, SourceRow>();
    let reports = 0;
    results.forEach((result, index) => {
      if (result.status !== "fulfilled") return;
      reports += 1;
      const report = result.value;
      const entry = entries[index]!;
      report.body_json.claims.forEach((claim, claimIndex) => {
        for (const { citation, locator } of evidenceForClaim(report, claim.id)) {
          const file = locator.find((item) => item.label === "文件")?.value ?? citation.source_id;
          const commit = locator.find((item) => item.label === "提交")?.value ?? null;
          const link = locator.find((item) => item.label === "源码链接")?.href ?? null;
          const key = `${file}|${citation.source_version_id}`;
          const group = groups.get(key) ?? { key, file, commit, link, chunks: 0, tasks: [], claimIndexes: [] };
          group.chunks += 1;
          if (!group.tasks.some((task) => task.taskId === entry.taskId)) {
            group.tasks.push({ taskId: entry.taskId, goal: entry.goal ?? report.body_json.goal });
          }
          if (!group.claimIndexes.includes(claimIndex + 1)) group.claimIndexes.push(claimIndex + 1);
          groups.set(key, group);
        }
      });
    });
    setError(reports === 0 ? "已记录的任务都没有可读报告；来源只在报告生成后才会出现。" : null);
    setRows([...groups.values()].sort((a, b) => b.chunks - a.chunks));
  }, []);

  useEffect(() => { void load(); }, [load]);

  const filtered = (rows ?? []).filter((row) =>
    !query.trim() || row.file.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <>
      <PageHeader
        eyebrow="研究资料"
        title="被引用过的来源"
        subtitle="这里汇总本浏览器记录里、报告实际引用过的来源文件。来源只在报告生成后产生，不能提前浏览或上传资料库。"
        actions={<button className="btn btn-secondary" type="button" onClick={() => void load()}>重新扫描</button>}
      />

      {rows === null ? <LoadingRegion label="正在读取已记录任务的报告引用…" /> : null}
      {error ? <ErrorNotice title="没有可汇总的引用">{error}</ErrorNotice> : null}

      {rows && !rows.length && !error ? (
        <EmptyState title="还没有被引用的来源" actions={<Link className="btn btn-primary" href="/research/new">新建研究</Link>}>
          完成一次带来源的研究后，报告里的引用会汇总到这里。
        </EmptyState>
      ) : null}

      {rows && rows.length ? (
        <>
          <div className="toolbar">
            <SearchInput value={query} onChange={setQuery} placeholder="按文件名筛选" label="按文件名筛选来源" />
            <span className="toolbar-spacer" />
            <span className="tiny muted">已扫描 {scanned} 条本浏览器记录 · {rows.length} 个来源</span>
          </div>

          <div className="table-wrap panel">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">来源文件</th>
                  <th scope="col">固定提交</th>
                  <th scope="col">被引用</th>
                  <th scope="col">涉及研究</th>
                  <th scope="col" className="cell-actions">源码</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((row) => (
                  <tr key={row.key}>
                    <td>
                      <span className="row-title mono">{row.file}</span>
                      <span className="row-sub">结论 {row.claimIndexes.slice(0, 6).join("、")}{row.claimIndexes.length > 6 ? "…" : ""}</span>
                    </td>
                    <td className="tiny muted mono nowrap">{row.commit ? row.commit.slice(0, 12) : "未返回"}</td>
                    <td className="tiny muted nowrap">{row.chunks} 条</td>
                    <td>
                      {row.tasks.slice(0, 2).map((task) => (
                        <Link className="link-action block-link" key={task.taskId} href={`/research/${task.taskId}/sources`}>
                          {task.goal.slice(0, 18)}…
                        </Link>
                      ))}
                    </td>
                    <td className="cell-actions">
                      {row.link
                        ? <a className="link-action" href={row.link} target="_blank" rel="noopener noreferrer">打开<Icon name="external" size={12} /></a>
                        : <span className="tiny muted">无链接</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!filtered.length ? <p className="panel-empty">按「{query}」没有匹配的来源文件。</p> : null}
        </>
      ) : null}

      <CapabilityGap>
        后端没有资料库或文档上传接口。研究资料只能来自研究执行时读取的公开来源，这里只做汇总展示，不能新增、编辑或删除来源。
      </CapabilityGap>
    </>
  );
}
