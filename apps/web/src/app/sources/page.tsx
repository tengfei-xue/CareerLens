"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import PageHeader from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { Toolbar, ToolbarSpacer } from "../../components/ui/toolbar";
import LibraryTabs, { learningResourcesHref, learningSelection, type LearningSearchParams } from "../../components/sources/library-tabs";
import LearningDiscovery from "../../components/sources/learning-discovery";
import { SearchInput } from "../../components/ui/toolbar";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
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

const TABLE_BASE = "w-full border-collapse text-left text-12 [&_th]:h-[38px] [&_th]:bg-surface-row [&_th]:px-3 [&_th]:border-b [&_th]:border-line [&_th]:text-ink-muted [&_th]:font-semibold [&_th]:whitespace-nowrap [&_td]:h-(--touch-min) [&_td]:border-b [&_td]:border-line-quiet [&_td]:px-3 [&_td]:py-2 [&_td]:text-ink-secondary [&_td]:align-middle [&_tbody_tr:last-child_td]:border-b-0 [&_tbody_tr:hover_td]:bg-surface-row";
const ACTIONS_CELL = "text-right whitespace-nowrap";
const LINK = "inline-flex items-center";
const SOURCE_TABLE = "overflow-auto rounded-card border border-line bg-paper max-lg:[&_table]:block max-lg:[&_table]:w-full max-lg:[&_table]:min-w-0 max-lg:[&_thead]:absolute max-lg:[&_thead]:h-px max-lg:[&_thead]:w-px max-lg:[&_thead]:overflow-hidden max-lg:[&_thead]:[clip-path:inset(50%)] max-lg:[&_tbody]:block max-lg:[&_tbody_tr]:flex max-lg:[&_tbody_tr]:flex-col max-lg:[&_tbody_tr]:gap-1 max-lg:[&_tbody_tr]:border-b max-lg:[&_tbody_tr]:border-line max-lg:[&_tbody_tr]:p-4 max-lg:[&_tbody_tr:last-child]:border-b-0 max-lg:[&_tbody_td]:block max-lg:[&_tbody_td]:h-auto max-lg:[&_tbody_td]:w-full max-lg:[&_tbody_td]:min-w-0 max-lg:[&_tbody_td]:border-0 max-lg:[&_tbody_td]:p-0 max-lg:[&_tbody_td:nth-child(2)]:before:content-['固定提交：'] max-lg:[&_tbody_td:nth-child(3)]:before:content-['被引用：'] max-lg:[&_tbody_td:nth-child(4)]:before:content-['相关准备任务：'] max-lg:[&_tbody_td:nth-child(2)]:before:text-ink-muted max-lg:[&_tbody_td:nth-child(3)]:before:text-ink-muted max-lg:[&_tbody_td:nth-child(4)]:before:block max-lg:[&_tbody_td:nth-child(4)]:before:text-ink-muted max-lg:[&_tbody_td:last-child]:flex max-lg:[&_tbody_td:last-child]:flex-wrap max-lg:[&_tbody_td:last-child]:items-center max-lg:[&_tbody_td:last-child]:gap-2 max-lg:[&_tbody_td:last-child]:justify-start max-lg:[&_tbody_td:last-child_button]:min-w-max max-lg:[&_tbody_td:nth-child(2)]:whitespace-normal max-lg:[&_tbody_td:nth-child(3)]:whitespace-normal max-lg:[&_tbody_td:nth-child(2)]:[overflow-wrap:anywhere] max-lg:[&_tbody_td:nth-child(3)]:[overflow-wrap:anywhere]";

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
    <>
      <PageHeader
        title="学习资料"
        subtitle="查找面试准备所需的资料，保存有用的链接和笔记。"
        actions={<Button type="button" disabled={rows === null} onClick={() => setRefresh((value) => value + 1)}>刷新成果引用</Button>}
      />
      <LibraryTabs roleId={roleScope} draftId={draftId} />
      {draftId ? <Button variant="link" asChild className="min-h-(--touch-min)"><Link href={"/research/new?" + new URLSearchParams({ draftId })}>返回准备草案</Link></Button> : null}
      <LearningDiscovery requestedRole={requestedRole} onRoleChange={setRoleScope} />
      <SourceCatalog />
      <div className="mt-6 mb-4 flex items-center justify-between gap-4 border-b border-line pb-3 max-md:flex-col max-md:items-stretch max-md:gap-3">
        <h2 className="m-0 text-18 text-ink">成果引用过的资料</h2>
        <Button variant="secondary" asChild className="max-md:w-full max-md:justify-center"><Link href={savedHref}>管理我的收藏</Link></Button>
      </div>
      <p className="m-0 text-12 text-ink-muted" role="status" aria-live="polite">{notice}</p>

      {rows === null ? <LoadingRegion label="正在读取成果引用…" /> : null}
      {error ? <ErrorNotice title={rows?.length ? "部分资料暂不可读" : "暂时无法读取成果引用"}>{error}</ErrorNotice> : null}

      {rows && !rows.length && !error ? (
        <EmptyState title="还没有可汇总的资料" actions={<Button asChild><Link href={savedHref}>添加资料</Link></Button>}>
          你可以先保存自己的学习链接；准备任务完成后，成果引用也会汇总到这里。
        </EmptyState>
      ) : null}

      {rows && rows.length ? (
        <>
          <Toolbar className="items-end">
            <SearchInput value={query} onChange={setQuery} placeholder="按文件名筛选" label="按文件名筛选来源" />
            <ToolbarSpacer />
            <span className="text-12 text-ink-muted">最近 {scanned} 份成果 · {rows.length} 个来源</span>
          </Toolbar>

          <div className={SOURCE_TABLE}>
            <table className={TABLE_BASE}>
              <thead>
                <tr>
                  <th scope="col">来源文件</th>
                  <th scope="col">固定提交</th>
                  <th scope="col">被引用</th>
                  <th scope="col">相关准备任务</th>
                  <th scope="col" className="text-right">源码</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((row) => (
                  <tr key={row.key}>
                    <td>
                      <span className="block font-mono text-13 font-semibold text-ink [overflow-wrap:anywhere]">{row.file}</span>
                      <span className="mt-1 block text-12 text-ink-muted [overflow-wrap:anywhere]">结论 {row.claimIndexes.slice(0, 6).join("、")}{row.claimIndexes.length > 6 ? "…" : ""}</span>
                    </td>
                    <td className="font-mono whitespace-nowrap text-ink-muted">{row.commit ? row.commit.slice(0, 12) : "未返回"}</td>
                    <td className="text-12 whitespace-nowrap text-ink-muted">{row.chunks} 条</td>
                    <td>
                      {row.tasks.slice(0, 2).map((task) => (
                        <Button variant="link" asChild key={task.taskId} className="block h-auto whitespace-normal text-left [overflow-wrap:anywhere]">
                          <Link href={`/research/${task.taskId}/sources`}>
                          {task.goal.length > 18 ? task.goal.slice(0, 18) + "…" : task.goal}
                          </Link>
                        </Button>
                      ))}
                    </td>
                    <td className={ACTIONS_CELL}>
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
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!filtered.length ? <p className="m-0 p-4 text-13 text-ink-muted">按「{query}」没有匹配的来源文件。</p> : null}
        </>
      ) : null}

      <p className="mt-5 mb-0 border-t border-line-quiet pt-4 text-12 text-ink-muted">汇总当前工作区最近 12 份成果的引用。<Link className="text-action underline-offset-3" href="/results">查看全部成果</Link></p>
    </>
  );
}
