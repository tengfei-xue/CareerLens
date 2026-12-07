"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import PageHeader from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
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
      setError(reports === 0 ? "暂时无法读取这些报告的引用，可刷新重试。" : reports < entries.length ? "部分报告暂不可读，已显示成功读取的引用。" : null);
      setRows([...groups.values()].sort((a, b) => b.chunks - a.chunks));
    }
    void load().catch(() => {
      if (signal.aborted) return;
      setRows([]);
      setError("暂时无法读取当前工作区的报告目录，可刷新重试。");
    });
    return () => controller.abort();
  }, [refresh, roleScope]);

  const filtered = (rows ?? []).filter((row) =>
    !query.trim() || row.file.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-4">
      <PageHeader
        title="学习资料"
        actions={<Button variant="secondary" asChild><Link href={savedHref}>管理我的收藏</Link></Button>}
      />
      <LibraryTabs roleId={roleScope} draftId={draftId} />
      <div className="mt-1 grid min-w-0 flex-1 grid-cols-12 items-start gap-x-10 gap-y-6 max-xl:grid-cols-1">
        <section className="min-w-0 xl:col-span-8" aria-labelledby="learning-discovery-heading">
          <LearningDiscovery requestedRole={requestedRole} onRoleChange={setRoleScope} />
        </section>

        <aside className="min-w-0 xl:col-span-4 xl:border-l xl:border-line xl:pl-8" aria-labelledby="cited-sources-heading">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 pb-2">
            <h2 className="m-0 text-15 font-(--weight-section) leading-[1.35] text-ink" id="cited-sources-heading">报告引用过的资料</h2>
            <Button variant="quiet" size="sm" type="button" disabled={rows === null}
              onClick={() => setRefresh((value) => value + 1)}>刷新</Button>
          </div>
          <p className="m-0 pb-3 text-12 leading-[1.55] text-ink-muted">
            {rows ? `${rows.length} 个来源 · 固定到引用时的提交版本` : "正在汇总最近报告的引用"}
          </p>
          <div>
          <p className="m-0 text-12 text-ink-muted" role="status" aria-live="polite">{notice}</p>

          {rows === null ? <LoadingRegion label="正在读取报告引用…" /> : null}
          {error ? <ErrorNotice title={rows?.length ? "部分资料暂不可读" : "暂时无法读取报告引用"}>{error}</ErrorNotice> : null}

          {rows && !rows.length && !error ? (
            <p className="m-0 py-3 text-13 leading-[1.6] text-ink-secondary">完成一次面试准备后，报告里引用过的仓库与文件会汇总到这里，并保留固定提交版本。</p>
          ) : null}

          {rows && rows.length ? (
            <>
              <div className="pb-1">
                <SearchInput value={query} onChange={setQuery} placeholder="按文件名筛选" label="按文件名筛选来源" fluid />
              </div>

              <ul className="m-0 list-none p-0">
                {filtered.map((row) => (
                  <li className="grid min-w-0 gap-1.5 border-b border-line-quiet py-3 last:border-b-0" key={row.key}>
                    <div className="grid min-w-0 gap-1">
                      <span className="font-mono text-12 font-(--weight-control) text-ink [overflow-wrap:anywhere]" title={row.commit ? `固定提交 ${row.commit}` : undefined}>{row.file}</span>
                      <span className="text-12 text-ink-muted [overflow-wrap:anywhere]">{row.chunks} 条引用</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-4">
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
                      {row.tasks.length ? [...new Map(row.tasks.map((task) => [task.goal, task])).values()].slice(0, 1).map((task) => (
                        <Link className="min-w-0 text-12 text-ink-muted no-underline hover:text-action [overflow-wrap:anywhere]" key={task.taskId} href={`/research/${task.taskId}/sources`}>
                          {task.goal.length > 16 ? task.goal.slice(0, 16) + "…" : task.goal}
                        </Link>
                      )) : null}
                    </div>
                  </li>
                ))}
              </ul>
              {!filtered.length ? <p className="m-0 p-4 text-13 text-ink-muted">按「{query}」没有匹配的来源文件。</p> : null}
            </>
          ) : null}

          {rows?.length ? <p className="mt-3 mb-0 border-t border-line-quiet pt-3 text-12 text-ink-muted">最近 12 份报告。<Link className="text-ink-secondary underline-offset-3 hover:text-action" href="/results">查看全部报告</Link></p> : null}
          </div>
        </aside>
      </div>

      <div className="mt-6 border-t border-line pt-1">
        <SourceCatalog />
      </div>
    </div>
  );
}
