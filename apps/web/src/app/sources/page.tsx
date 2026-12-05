"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import PageHeader from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { Toolbar } from "../../components/ui/toolbar";
import LibraryTabs, { learningResourcesHref, learningSelection, type LearningSearchParams } from "../../components/sources/library-tabs";
import LearningDiscovery from "../../components/sources/learning-discovery";
import { SearchInput } from "../../components/ui/toolbar";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { resourceErrorMessage, saveResource } from "../../lib/saved-resources-api";
import { fetchResearchReport } from "../../lib/research-api";
import { evidenceForClaim } from "../../lib/report-view";
import { fetchTaskCatalog } from "../../lib/task-catalog";
import { Button } from "../../components/ui/shadcn";
import SourceCatalog from "./source-catalog";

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

const SOURCE_ROW = "grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-6 gap-y-1 border-b border-line-quiet  py-3.5 last:border-b-0 hover:bg-surface-row ";
const LINK = "inline-flex items-center";

export default function SourcesLibraryPage({ searchParams }: { searchParams: Promise<LearningSearchParams> }) {
  const selection = learningSelection(use(searchParams));
  return <SourcesWorkspace key={selection.roleId} requestedRole={selection.roleId} draftId={selection.draftId} />;
}

function SourcesWorkspace({ requestedRole, draftId }: { requestedRole: string; draftId: string }) {
  const [roleScope, setRoleScope] = useState(requestedRole);
  const savedHref = learningResourcesHref("/sources/saved", roleScope, draftId);
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [scanned, setScanned] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState<string | null>(null);

  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setRows(null);
    setScanned(0);
    setError(null);
    async function load() {
      const catalog = await fetchTaskCatalog({ resultsOnly: true, roleId: roleScope, signal });
      if (signal.aborted) return;
      const entries = catalog.items.filter((item) => item.report_available).slice(0, 12);
      setScanned(entries.length);
      if (!entries.length) {
        setRows([]);
        return;
      }
      const results = await Promise.allSettled(entries.map((entry) => fetchResearchReport(entry.task_id, signal)));
      if (signal.aborted) return;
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
            if (!group.tasks.some((task) => task.taskId === entry.task_id)) {
              group.tasks.push({ taskId: entry.task_id, goal: entry.goal });
            }
            if (!group.claimIndexes.includes(claimIndex + 1)) group.claimIndexes.push(claimIndex + 1);
            groups.set(key, group);
          }
        });
      });
      setError(reports === 0 ? "暂时无法读取这些成果的引用，可刷新重试。" : reports < entries.length ? "部分成果暂不可读，已显示成功读取的引用。" : null);
      setRows([...groups.values()].sort((a, b) => b.chunks - a.chunks));
    }
    void load().catch(() => {
      if (signal.aborted) return;
      setRows([]);
      setError("暂时无法读取当前工作区的成果目录，可刷新重试。");
    });
    return () => controller.abort();
  }, [refresh, roleScope]);

  const filtered = (rows ?? []).filter((row) =>
    !query.trim() || row.file.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-4">
      <PageHeader
        title="学习资料"
        subtitle="先看成果实际用过的资料，再按需查找和收藏。"
        actions={<Button variant="secondary" asChild><Link href={savedHref}>管理我的收藏</Link></Button>}
      />
      <LibraryTabs roleId={roleScope} draftId={draftId} />
      <div className="mt-5 grid min-w-0 flex-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="flex min-w-0 flex-1 flex-col gap-4">
          <LearningDiscovery requestedRole={requestedRole} onRoleChange={setRoleScope} />
        </div>

        <aside className="grid min-w-0 content-start gap-4" aria-label="资料汇总">
        <details className="group min-w-0 overflow-hidden rounded-card border border-line bg-paper">
          <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3.5 transition-colors hover:bg-surface-row [&::-webkit-details-marker]:hidden">
            <span className="min-w-0">
              <span className="block text-13 font-(--weight-section) leading-[1.4] text-ink">资料汇总</span>
              <span className="mt-0.5 block text-11 leading-[1.5] text-ink-muted">{rows ? `成果引用 ${rows.length} 个来源 · 目录可检索全部资料` : "正在汇总最近成果的引用"}</span>
            </span>
            <svg aria-hidden="true" className="size-4 flex-none text-ink-muted transition-transform group-open:rotate-180" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M4 6.5 8 10.5 12 6.5" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </summary>
          <div className="border-t border-line-quiet px-4 py-2">
          <div className="flex items-center justify-between gap-3 py-2">
            <span className="text-12 text-ink-muted">成果引用过的资料</span>
            <Button variant="quiet" size="sm" type="button" disabled={rows === null}
              onClick={() => setRefresh((value) => value + 1)}>刷新</Button>
          </div>
          <p className="m-0 text-12 text-ink-muted" role="status" aria-live="polite">{notice}</p>

          {rows === null ? <LoadingRegion label="正在读取成果引用…" /> : null}
          {error ? <ErrorNotice title={rows?.length ? "部分资料暂不可读" : "暂时无法读取成果引用"}>{error}</ErrorNotice> : null}

          {rows && !rows.length && !error ? (
            <div className="grid gap-1 py-5">
              <p className="m-0 text-13 text-ink-secondary">完成一次准备任务后，成果里引用过的仓库与文件会汇总到这里，并保留固定提交版本。</p>
            </div>
          ) : null}

          {rows && rows.length ? (
            <>
              <div className="py-2">
              <Toolbar className="items-end">
                <SearchInput value={query} onChange={setQuery} placeholder="按文件名筛选" label="按文件名筛选来源" fluid />
              </Toolbar>
              </div>

              <ul className="m-0 list-none p-0">
                {filtered.map((row) => (
                  <li className={SOURCE_ROW + " -mx-4"} key={row.key}>
                    <div className="grid min-w-0 gap-1">
                      <span className="font-mono text-13 font-(--weight-control) text-ink [overflow-wrap:anywhere]" title={row.commit ? `固定提交 ${row.commit}` : undefined}>{row.file}</span>
                      <span className="text-12 text-ink-muted [overflow-wrap:anywhere]">{row.chunks} 条引用 · 结论 {row.claimIndexes.slice(0, 6).join("、")}{row.claimIndexes.length > 6 ? "…" : ""}</span>
                      {row.tasks.length ? <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-0.5">
                        {row.tasks.slice(0, 2).map((task) => (
                          <Link className="min-w-0 text-12 text-ink-secondary no-underline hover:text-action" key={task.taskId} href={`/research/${task.taskId}/sources`}>
                            {task.goal.length > 28 ? task.goal.slice(0, 28) + "…" : task.goal}
                          </Link>
                        ))}
                      </div> : null}
                    </div>
                    <div className="flex flex-none items-center gap-x-4">
                      {row.link
                        ? <><Button variant="link" asChild className={LINK}><a href={row.link} target="_blank" rel="noopener noreferrer">打开<Icon name="external" size={12} /></a></Button>
                          <Button variant="link" type="button" className={LINK} disabled={saving !== null} onClick={async () => {
                            setSaving(row.key);
                            try {
                              await saveResource(crypto.randomUUID(), { expected_revision: 0, title: row.file.slice(0,160), url: row.link,
                                category: "", note: "", tags: [], source_id: row.sourceId, source_version_id: row.versionId });
                              setNotice("已加入我的收藏，可继续添加分类和备注。");
                            } catch (cause) { setNotice(resourceErrorMessage(cause)); }
                            finally { setSaving(null); }
                          }}>{saving === row.key ? "正在收藏…" : "收藏"}</Button></>
                        : <span className="text-12 text-ink-muted">无链接</span>}
                    </div>
                  </li>
                ))}
              </ul>
              {!filtered.length ? <p className="m-0 p-4 text-13 text-ink-muted">按「{query}」没有匹配的来源文件。</p> : null}
            </>
          ) : null}

          {rows?.length ? <p className="mt-4 mb-0 border-t border-line-quiet pt-4 text-12 text-ink-muted">汇总当前工作区最近 12 份成果的引用。<Link className="text-ink-secondary underline-offset-3 hover:text-action" href="/results">查看全部成果</Link></p> : null}
          <div className="mt-4 border-t border-line-quiet pt-1">
            <SourceCatalog />
          </div>
          </div>
        </details>
        </aside>
      </div>
    </div>
  );
}
