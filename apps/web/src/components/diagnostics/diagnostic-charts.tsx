"use client";

/* 两张图都用 Recharts 画：容器高度由外层固定（h-64），ResponsiveContainer 跟着宽度铺开，
   悬停高亮与 Tooltip 交给图表库，不手搓。 */

import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { DimensionSummary, DiagnosticSnapshot } from "../../lib/diagnostics-aggregate";

const TOOLTIP_PROPS = {
  cursor: { fill: "rgba(15,23,42,0.03)" },
  contentStyle: {
    backgroundColor: "#0f172a",
    border: "none",
    borderRadius: 8,
    padding: "8px 10px",
    color: "#ffffff",
    fontSize: 12,
    boxShadow: "0 10px 30px rgba(15,23,42,0.18)",
  },
  labelStyle: { color: "#ffffff", fontSize: 12, fontWeight: 600, marginBottom: 2 },
  itemStyle: { color: "#ffffff", fontSize: 12, padding: 0 },
} as const;

/* 能力维度覆盖度：我的背景 vs 岗位平均要求，逐维度并排两根柱。
   数据只来自后端真实要求聚合出的 summaries，后端没给的维度不出现，也不补假柱子。 */
export function DimensionChart({ summaries }: { summaries: readonly DimensionSummary[] }) {
  const data = summaries.map((summary) => ({
    name: summary.short,
    label: summary.label,
    myScore: summary.coverage ?? 0,
    avgRequirement: summary.demand ?? 0,
  }));
  return (
    <div className="h-64 w-full min-w-0">
      {!summaries.length ? (
        <p className="m-0 grid h-full place-items-center text-[12.5px] text-slate-400">还没有可对照的岗位要求</p>
      ) : (
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 10, right: 8, left: 0, bottom: 0 }} barGap={4}>
            <CartesianGrid vertical={false} stroke="rgba(15,23,42,0.05)" />
            <XAxis dataKey="name" tickLine={false} axisLine={false} tick={{ fontSize: 11.5, fill: "#475569" }} />
            <YAxis domain={[0, 100]} tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "#64748b" }} tickFormatter={(value) => `${value}%`} width={44} />
            <Tooltip
              {...TOOLTIP_PROPS}
              formatter={(value, key) => [`${value}%`, String(key)]}
              labelFormatter={(_label, payload) => String(payload?.[0]?.payload?.label ?? "")}
            />
            <Bar dataKey="myScore" name="我的背景" fill="#0066ff" radius={[6, 6, 0, 0]} barSize={22} />
            <Bar dataKey="avgRequirement" name="岗位平均要求" fill="#cbd5e1" radius={[6, 6, 0, 0]} barSize={22} />
          </BarChart>
        </ResponsiveContainer>
      )}
    </div>
  );
}

/* 综合匹配度变化趋势：按时间正序连成折线；真实有几条快照就画几个点，不补历史点。 */
export function TrendChart({ snapshots }: { snapshots: readonly DiagnosticSnapshot[] }) {
  const points = [...snapshots]
    .filter((snapshot) => snapshot.score !== null)
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const scores = points.map((snapshot) => snapshot.score ?? 0);
  const label = (at: string) => new Date(at).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
  const data = points.map((snapshot) => ({ name: label(snapshot.at), score: snapshot.score ?? 0 }));
  return (
    <div className="relative h-64 w-full min-w-0">
      {!points.length ? (
        <p className="m-0 grid h-full place-items-center text-[12.5px] text-slate-400">还没有带匹配度的诊断快照</p>
      ) : (
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 12, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="rgba(15,23,42,0.05)" />
            <XAxis dataKey="name" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "#64748b" }} />
            <YAxis
              domain={[Math.max(0, Math.min(...scores) - 10), Math.min(100, Math.max(...scores) + 5)]}
              tickLine={false}
              axisLine={false}
              tick={{ fontSize: 11, fill: "#64748b" }}
              tickFormatter={(value) => `${value}%`}
              width={44}
            />
            <Tooltip {...TOOLTIP_PROPS} formatter={(value) => [`${value}%`, "综合匹配度"]} />
            <Line
              type="monotone"
              dataKey="score"
              name="综合匹配度"
              stroke="#0066ff"
              strokeWidth={2.5}
              dot={{ r: 4.5, fill: "#ffffff", stroke: "#0066ff", strokeWidth: 2 }}
              activeDot={{ r: 6 }}
            />
          </LineChart>
        </ResponsiveContainer>
      )}
      {points.length === 1 ? (
        <p className="pointer-events-none absolute inset-x-0 top-1/2 m-0 -translate-y-1/2 text-center text-[12.5px] text-slate-400">
          再运行 1 次诊断即可生成变化趋势
        </p>
      ) : null}
    </div>
  );
}
