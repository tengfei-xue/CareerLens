"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import PageHeader, { Surface, SurfaceHead } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { learningResourcesHref, learningSelection, type LearningSearchParams } from "../../lib/learning-resources-path";
import LearningDiscovery from "../../components/sources/learning-discovery";
import { SearchInput } from "../../components/ui/toolbar";
import { ErrorNotice } from "../../components/ui/states";
import { resourceErrorMessage, saveResource } from "../../lib/saved-resources-api";
import { fetchCitationSources } from "../../lib/research-api";
import { locatorEntries } from "../../lib/report-view";
import { Button } from "../../components/ui/shadcn";
import SourcesTabs from "../../components/sources/sources-tabs";

type SourceRow = {
  key: string;
  file: string;
  commit: string | null;
  link: string | null;
  chunks: number;
  tasks: Array<{ taskId: string; goal: string }>;
  sourceId: string;
  versionId: string;
};

export default function SourcesLibraryPage({ searchParams }: { searchParams: Promise<LearningSearchParams> }) {
  const selection = learningSelection(use(searchParams));
  return <SourcesWorkspace key={selection.roleId + selection.gap} requestedRole={selection.roleId} draftId={selection.draftId} gap={selection.gap} />;
}

function SourcesWorkspace({ requestedRole, draftId, gap }: { requestedRole: string; draftId: string; gap: string }) {
  const [roleScope, setRoleScope] = useState(requestedRole);
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [truncatedAt, setTruncatedAt] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState<string | null>(null);

  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setRows(null);
    setTruncatedAt(null);
    setError(null);
    async function load() {
      const summary = await fetchCitationSources(roleScope, signal);
      if (signal.aborted) return;
      const { reports_scanned: scanned, reports_unreadable: unreadable } = summary;
      setTruncatedAt(summary.truncated ? scanned + unreadable : null);
      setError(unreadable === 0 ? null : scanned === 0
        ? "暂时无法读取这些报告的引用，可刷新重试。" : "部分报告暂不可读，已显示成功读取的引用。");
      setRows(summary.items.map((item) => {
        const locator = locatorEntries(item.locator_json);
        return {
          key: `${item.file}|${item.source_version_id}`,
          file: item.file,
          commit: locator.find((entry) => entry.label === "提交")?.value ?? null,
          link: locator.find((entry) => entry.label === "源码链接")?.href ?? null,
          chunks: item.citation_count,
          tasks: item.tasks.map((task) => ({ taskId: task.task_id, goal: task.goal })),
          sourceId: item.source_id,
          versionId: item.source_version_id,
        };
      }));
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
  const savedHref = learningResourcesHref("/sources/saved", roleScope, draftId);
  const addHref = `${savedHref}${savedHref.includes("?") ? "&" : "?"}add=1`;

  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-4">
      <PageHeader title="我的资料"
        note="准备时引用的资料都在这里：按岗位要求查找公开资料，或保存自己的链接、笔记和文件。"
        /* 本页唯一的主操作是「查找资料」；添加自己的资料属于另一个页签的入口，
           用次级样式承接，避免同一屏出现两个实心主按钮。 */
        actions={<Button variant="secondary" asChild><Link href={addHref}>添加资料</Link></Button>} />
      <SourcesTabs active="discover" roleId={roleScope} draftId={draftId} />
      <div className="mt-1 flex min-w-0 flex-1 flex-col gap-5">
        <Surface labelledBy="learning-discovery-heading">
          <SurfaceHead id="learning-discovery-heading" title="按岗位要求找资料" />
          <LearningDiscovery requestedRole={requestedRole} requestedGap={gap} onRoleChange={setRoleScope} />
        </Surface>

        {rows === null ? <p className="m-0 text-13 text-ink-muted" role="status">正在汇总报告引用…</p> : null}
          {rows === null ? null : error || rows.length ? <Surface labelledBy="report-sources-heading" className="flex flex-col">
          <SurfaceHead id="report-sources-heading" title="报告里引用过的资料"
            note={truncatedAt !== null ? `${rows.length} 个来源 · 仅汇总最近 ${truncatedAt} 份报告` : `${rows.length} 个来源`}
            action={<Button variant="quiet" size="sm" type="button" onClick={() => setRefresh((value) => value + 1)}>刷新</Button>} />
          <div className="min-w-0">
          <div className="m-0 flex min-h-8 flex-wrap items-center gap-2 text-12 text-ink-muted">
            <p className="m-0" role="status" aria-live="polite">{notice}</p>
            {notice.includes("已加入我的收藏") ? <Link className="text-12 font-(--weight-control) text-action-text no-underline hover:underline" href="/sources/saved">查看我的收藏</Link> : null}
          </div>

          {error ? <ErrorNotice title={rows?.length ? "部分资料暂不可读" : "暂时无法读取报告引用"}>{error}</ErrorNotice> : null}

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
                        ? <>{/* 这一行的决定是「收藏」；「打开」只是看一眼原文，降为文字链，
                              免得一行里出现两个同重量的按钮。 */}
                          <Button variant="link" size="sm" asChild><a href={row.link} target="_blank" rel="noopener noreferrer">打开<Icon name="external" size={12} /></a></Button>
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
                        <Link className="min-w-0 text-12 font-(--weight-control) text-action-text no-underline hover:text-action-hover hover:underline [overflow-wrap:anywhere]" key={task.taskId} href={`/research/${task.taskId}/sources`}>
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
        </Surface> : null}
      </div>

    </div>
  );
}
