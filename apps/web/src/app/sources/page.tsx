"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import PageHeader, { Surface } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { learningResourcesHref, learningSelection, type LearningSearchParams } from "../../lib/learning-resources-path";
import LearningDiscovery from "../../components/sources/learning-discovery";
import { SearchInput } from "../../components/ui/toolbar";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { resourceErrorMessage, saveResource } from "../../lib/saved-resources-api";
import { fetchResearchReport } from "../../lib/research-api";
import { evidenceForClaim } from "../../lib/report-view";
import { fetchTaskCatalog } from "../../lib/task-catalog";
import { settleInBatches } from "../../lib/settle-in-batches";
import { Button } from "../../components/ui/shadcn";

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

const REPORT_CONCURRENCY = 6;

export default function SourcesLibraryPage({ searchParams }: { searchParams: Promise<LearningSearchParams> }) {
  const selection = learningSelection(use(searchParams));
  return <SourcesWorkspace key={selection.roleId + selection.gap} requestedRole={selection.roleId} draftId={selection.draftId} gap={selection.gap} />;
}

function SourcesWorkspace({ requestedRole, draftId, gap }: { requestedRole: string; draftId: string; gap: string }) {
  const [roleScope, setRoleScope] = useState(requestedRole);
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
      const results = await settleInBatches(entries, REPORT_CONCURRENCY,
        (entry) => fetchResearchReport(entry.task_id, signal));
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
      <PageHeader title="学习资料"
        actions={<Button variant="secondary" asChild><Link href={learningResourcesHref("/sources/saved", roleScope, draftId)}>我的收藏</Link></Button>} />
      <div className="mt-1 flex min-w-0 flex-1 flex-col gap-6">
        <Surface labelledBy="learning-discovery-heading">
          <h2 id="learning-discovery-heading" className="sr-only">按岗位要求找资料</h2>
          <LearningDiscovery requestedRole={requestedRole} requestedGap={gap} onRoleChange={setRoleScope} />
        </Surface>

        <details className="min-w-0 rounded-card bg-paper">
          <summary className="flex cursor-pointer list-none flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-5 py-4 marker:content-none [&::-webkit-details-marker]:hidden">
            <span className="text-15 font-(--weight-section) text-ink">报告里引用过的资料</span>
            <span className="text-12 tabular-nums text-ink-muted">{rows === null ? "正在汇总…" : `${rows.length} 个来源`}</span>
          </summary>
          <div className="border-t border-line-quiet px-5 pb-4">
          <div>
          <div className="m-0 flex flex-wrap items-center gap-2 text-12 text-ink-muted">
            <p className="m-0" role="status" aria-live="polite">{notice}</p>
            {notice.includes("已加入我的收藏") ? <Link className="text-12 font-(--weight-control) text-action no-underline hover:underline" href="/sources/saved">查看我的收藏</Link> : null}
            <Button variant="quiet" size="sm" type="button" disabled={rows === null}
              onClick={() => setRefresh((value) => value + 1)}>刷新</Button>
          </div>

          {rows === null ? <LoadingRegion label="正在读取报告引用…" /> : null}
          {error ? <ErrorNotice title={rows?.length ? "部分资料暂不可读" : "暂时无法读取报告引用"}>{error}</ErrorNotice> : null}

          {rows && !rows.length && !error ? (
            <p className="m-0 py-3 text-13 leading-[1.6] text-ink-secondary">报告里引用过的资料会汇总到这里。</p>
          ) : null}

          {rows && rows.length ? (
            <>
              {rows.length > 3 ? <div className="pb-1">
                <SearchInput value={query} onChange={setQuery} placeholder="按文件名筛选" label="按文件名筛选来源" fluid />
              </div> : null}

              <ul className="m-0 list-none p-0">
                {filtered.map((row) => (
                  <li className="grid min-w-0 gap-1.5 border-b border-line-quiet py-3 last:border-b-0" key={row.key}>
                    <div className="grid min-w-0 gap-1">
                      <span className="font-mono text-12 font-(--weight-control) text-ink [overflow-wrap:anywhere]">{row.file}</span>
                      <span className="text-12 text-ink-muted [overflow-wrap:anywhere]">{row.chunks} 处引用</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-4">
                      {row.link
                        ? <><Button variant="secondary" size="sm" asChild><a href={row.link} target="_blank" rel="noopener noreferrer">打开<Icon name="external" size={12} /></a></Button>
                          <Button variant="secondary" size="sm" type="button" disabled={saving !== null} onClick={async () => {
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

          </div>
          </div>
        </details>
      </div>

    </div>
  );
}
