"use client";

import { useState } from "react";
import Link from "next/link";
import { practiceFromReview, type PracticePriority, type RoleInsights } from "../../lib/role-progress-api";
import { RoleApiError, type RoleRecord } from "../../lib/roles-api";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, SURFACE_CARD } from "../ui/saas-surface";

export default function InterviewSummary({ data, roles, refresh }: {
  data: RoleInsights;
  roles: RoleRecord[];
  refresh: () => void;
}) {
  const [adding, setAdding] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const [error, setError] = useState("");
  const decided = data.passed + data.rejected;
  if (!data.applied && !data.pending && !decided) return null;

  async function schedule(item: PracticePriority) {
    if (adding) return;
    setAdding(item.id);
    setError("");
    setAdded(null);
    try {
      await practiceFromReview(item.role_id, item);
      setAdded(item.role_id);
      refresh();
    } catch (cause) {
      setError(cause instanceof RoleApiError && cause.code === "SCHEDULE_ITEM_LIMIT"
        ? "每日安排已达容量上限。" : "无法确认练习是否已加入，请刷新复盘后核对。");
    } finally {
      setAdding(null);
    }
  }

  return <section aria-label="面试汇总" className={cn(SURFACE_CARD, "space-y-3 p-4 text-[13px] text-slate-700")}>
    <dl className="m-0 grid grid-cols-2 gap-3 sm:grid-cols-4">
      {[
        ["投递后面试（岗位）", data.applied ? data.interviewed + " / " + data.applied : "—"],
        ["已出结果轮次通过率", decided ? Math.round(100 * data.passed / decided) + "%" : "—"],
        ["等待反馈（轮）", data.pending], ["录用岗位", data.offers],
      ].map(([label, value]) => <div key={label}>
        <dt className="text-[12px] text-slate-500">{label}</dt>
        <dd className="m-0 mt-1 text-lg font-semibold text-slate-900 tabular-nums">{value}</dd>
      </div>)}
    </dl>
    {data.reasons.length > 0 && <div className="flex flex-wrap gap-x-4 gap-y-1">
      <span className="text-slate-500">未通过原因</span>
      {data.reasons.map(({ label, count }) => <span key={label}>{label} {count} 次</span>)}
    </div>}
    {data.priorities.map((item) => {
      const role = roles.find((row) => row.id === item.role_id);
      if (!role) return null;
      return <div key={item.id} className="flex items-center justify-between gap-2 border-t border-slate-100 pt-3">
        <div className="min-w-0 wrap-anywhere">
          <div className="text-[12px] text-slate-500">{[role.company, role.title].filter(Boolean).join(" · ")}{item.occurrences > 1 && " · 复盘提及 " + item.occurrences + " 次"}</div>
          <div className="mt-1 font-medium text-slate-900">{item.next_practice}</div>
        </div>
        <button type="button" className={cn(BTN_GHOST, "shrink-0 px-2 text-[12px] text-[#0066ff]")} disabled={!!adding} onClick={() => void schedule(item)}>
          {adding === item.id ? "正在加入…" : "加入每日安排"}
        </button>
      </div>;
    })}
    {added && <div role="status">练习已加入。<Link href={"/preparation?roleId=" + added} className="text-[#0066ff]">查看每日安排</Link></div>}
    {error && <div role="alert">{error} <button type="button" onClick={() => { setError(""); refresh(); }}>刷新复盘</button></div>}
  </section>;
}
