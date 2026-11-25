"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import LibraryTabs from "../../components/sources/library-tabs";
import LearningDiscovery from "../../components/sources/learning-discovery";
import { SearchInput } from "../../components/ui/toolbar";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { resourceErrorMessage, saveResource } from "../../lib/saved-resources-api";
import { fetchResearchReport } from "../../lib/research-api";
import { evidenceForClaim } from "../../lib/report-view";
import { readLedger } from "../../lib/task-ledger";
import SourceCatalog from "./source-catalog";
import "./sources.css";

type SourceRow = {
  key: string;
  file: string;
  commit: string | null;
  link: string | null;
  chunks: number;
  tasks: Array<{ taskId: string; goal: string }>;
  claimIndexes: number[];
  sourceId: string;
  versionId: string;
};

export default function SourcesLibraryPage() {
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [scanned, setScanned] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState<string | null>(null);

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
          const group = groups.get(key) ?? { key, file, commit, link, chunks: 0, tasks: [], claimIndexes: [], sourceId: citation.source_id, versionId: citation.source_version_id };
          group.chunks += 1;
          if (!group.tasks.some((task) => task.taskId === entry.taskId)) {
            group.tasks.push({ taskId: entry.taskId, goal: entry.goal ?? report.body_json.goal });
          }
          if (!group.claimIndexes.includes(claimIndex + 1)) group.claimIndexes.push(claimIndex + 1);
          groups.set(key, group);
        }
      });
    });
    setError(reports === 0 ? "已记录的任务暂时没有可读成果，可在成果生成后重新扫描。" : reports < entries.length ? "部分成果尚不可读，以下仅展示成功读取的引用。" : null);
    setRows([...groups.values()].sort((a, b) => b.chunks - a.chunks));
  }, []);

  useEffect(() => { void load(); }, [load]);

  const filtered = (rows ?? []).filter((row) =>
    !query.trim() || row.file.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <>
      <PageHeader
        title="学习资料"
        subtitle="查找面试准备所需的资料，保存有用的链接和笔记。"
        actions={<button className="btn btn-primary" type="button" onClick={() => void load()}>重新扫描</button>}
      />
      <LibraryTabs />
      <LearningDiscovery />
      <SourceCatalog />
      <h2 className="source-history-heading">成果引用过的资料</h2>
      <div className="source-library-tools"><Link href="/sources/saved" className="btn btn-secondary">管理我的收藏</Link></div>
      <p className="saved-notice" role="status" aria-live="polite">{notice}</p>

      {rows === null ? <LoadingRegion label="正在读取已记录任务的报告引用…" /> : null}
      {error ? <ErrorNotice title="部分资料暂不可读">{error}</ErrorNotice> : null}

      {rows && !rows.length && !error ? (
        <EmptyState title="还没有可汇总的资料" actions={<Link className="btn btn-primary" href="/sources/saved">添加资料</Link>}>
          你可以先保存自己的学习链接；准备任务完成后，成果引用也会汇总到这里。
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
                  <th scope="col">相关准备任务</th>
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
                        ? <><a className="link-action" href={row.link} target="_blank" rel="noopener noreferrer">打开<Icon name="external" size={12} /></a>
                          <button type="button" className="link-action" disabled={saving !== null} onClick={async () => {
                            setSaving(row.key);
                            try {
                              await saveResource(crypto.randomUUID(), { expected_revision: 0, title: row.file.slice(0,160), url: row.link,
                                category: "", note: "", tags: [], source_id: row.sourceId, source_version_id: row.versionId });
                              setNotice("已加入我的收藏，可继续添加分类和备注。");
                            } catch (cause) { setNotice(resourceErrorMessage(cause)); }
                            finally { setSaving(null); }
                          }}>{saving === row.key ? "正在收藏…" : "收藏"}</button></>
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

      <p className="tiny muted">此处汇总本浏览器最近12项准备任务的成果引用，不代表全网搜索结果；我的收藏独立保存在当前用户工作区。</p>
    </>
  );
}
