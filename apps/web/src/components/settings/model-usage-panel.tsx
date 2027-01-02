"use client";

import { useEffect, useState } from "react";
import { Download, RefreshCw } from "lucide-react";
import { fetchModelUsage, usageLabels, usageMoney, usageReceipt, USAGE_PAGE_SIZE, type UsagePage } from "../../lib/model-usage-api";
import { savePersonalExport } from "../../lib/privacy-api";
import { BTN_SECONDARY } from "./settings-controls";

export default function ModelUsagePanel() {
  const [page, setPage] = useState<UsagePage | null>(null);
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const request = new AbortController();
    setFailed(false);
    setPage(null);
    void fetchModelUsage(offset, request.signal).then((value) => {
      if (request.signal.aborted) return;
      if (offset && !value.items.length) setOffset(0);
      else setPage(value);
    }).catch(() => { if (!request.signal.aborted) setFailed(true); });
    return () => request.abort();
  }, [offset, reload]);

  return (
    <section aria-label="模型用量明细" className="mt-3 text-[13px] text-slate-700">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {failed ? <span role="alert">暂时无法读取用量</span> : page ? (
          <div className="flex flex-wrap gap-x-4 gap-y-1 tabular-nums">
            <span>共 {page.summary.requests} 笔</span><span>待核对 {page.summary.pending} 笔</span>
            <span>预留 {usageMoney(page.summary.held_micro)}</span>
            <span>已结算 {usageMoney(page.summary.settled_micro)}</span>
          </div>
        ) : <span role="status">正在读取用量…</span>}
        <button type="button" className={BTN_SECONDARY} onClick={() => setReload((n) => n + 1)} disabled={!page && !failed}>
          <RefreshCw aria-hidden className="size-3.5" />刷新用量
        </button>
      </div>
      {page?.items.map((row) => (
        <div key={row.operation_id} className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-3">
          <div className="min-w-0 space-y-1 [overflow-wrap:anywhere]">
            <div className="font-medium">{row.provider} · {row.model}</div>
            <div>{new Date(row.created_at).toLocaleString("zh-CN")} · {usageLabels[row.cost_status]}</div>
            <div className="flex flex-wrap gap-x-3 text-xs text-slate-600 tabular-nums">
              {row.reported_input_tokens !== null ? <span>输入 {row.reported_input_tokens} / 输出 {row.reported_output_tokens} token</span> : null}
              {row.reported_estimate_micro !== null ? <span>估算 {usageMoney(row.reported_estimate_micro)}</span> : null}
              <span>{row.invoice_cost_micro === null ? `预留 ${usageMoney(row.held_cost_micro)}` : `已结算 ${usageMoney(row.invoice_cost_micro)}`}</span>
            </div>
          </div>
          <button type="button" className={BTN_SECONDARY} onClick={() => savePersonalExport(usageReceipt(row))}>
            <Download aria-hidden className="size-3.5" />下载核对凭据
          </button>
        </div>
      ))}
      {page && page.summary.requests > USAGE_PAGE_SIZE ? (
        <nav aria-label="模型用量分页" className="mt-4 flex items-center justify-end gap-3">
          <button className={BTN_SECONDARY} disabled={!offset} onClick={() => setOffset(offset - USAGE_PAGE_SIZE)}>上一页</button>
          <span>第 {offset / USAGE_PAGE_SIZE + 1} 页</span>
          <button className={BTN_SECONDARY} disabled={offset + USAGE_PAGE_SIZE >= page.summary.requests} onClick={() => setOffset(offset + USAGE_PAGE_SIZE)}>下一页</button>
        </nav>
      ) : null}
    </section>
  );
}
