"use client";

/* 两张图都用原生 SVG 画：仓库里没有图表库，也不为了两张图引入一个。
   容器高度由外层固定（h-64），图形跟着容器宽度铺开，窗口变化时重新测量。 */

import { useEffect, useRef, useState } from "react";
import { cn } from "../ui/lib/utils";
import type { DimensionSummary } from "../../lib/diagnostics-aggregate";
import type { DiagnosticSnapshot } from "../../lib/diagnostics-aggregate";

function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setWidth(element.clientWidth);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/* 能力维度覆盖度：我的背景 vs 岗位平均要求，逐维度并排两根柱。
   加入 / 移出每日安排时，柱顶的「待补」标注随真实排入条数变化，覆盖度本身不凭空加分。 */
export function DimensionChart({
  summaries,
  scheduledByDimension,
}: {
  summaries: readonly DimensionSummary[];
  scheduledByDimension?: ReadonlyMap<string, number>;
}) {
  const [ref, width] = useWidth();
  const [hovered, setHovered] = useState<number | null>(null);
  const height = 240;
  const left = 36;
  const bottom = 30;
  const top = 10;
  const plotWidth = Math.max(0, width - left - 8);
  const plotHeight = height - top - bottom;
  const groupWidth = summaries.length ? plotWidth / summaries.length : 0;
  const barWidth = Math.min(26, Math.max(8, groupWidth * 0.3));
  const ticks = [0, 25, 50, 75, 100];
  const active = hovered === null ? null : summaries[hovered] ?? null;
  return (
    <div ref={ref} className="relative h-64 w-full min-w-0">
      {!summaries.length ? (
        <p className="m-0 grid h-full place-items-center text-[12.5px] text-slate-400">还没有可对照的岗位要求</p>
      ) : width > 0 ? (
        <svg className="h-full w-full" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="核心能力维度覆盖度：我的背景与岗位平均要求对比">
          {ticks.map((tick) => {
            const y = top + plotHeight - (tick / 100) * plotHeight;
            return (
              <g key={tick}>
                <line x1={left} x2={width - 8} y1={y} y2={y} stroke="rgba(15,23,42,0.05)" />
                <text x={left - 6} y={y + 3.5} textAnchor="end" className="fill-slate-400 text-[10.5px] tabular-nums">{tick}%</text>
              </g>
            );
          })}
          {summaries.map((summary, index) => {
            const center = left + groupWidth * index + groupWidth / 2;
            const coverage = summary.coverage ?? 0;
            const demand = summary.demand ?? 0;
            const coverageHeight = (coverage / 100) * plotHeight;
            const demandHeight = (demand / 100) * plotHeight;
            const pending = summary.requirementCount - summary.hits;
            const scheduled = Math.min(pending, scheduledByDimension?.get(summary.dimension) ?? 0);
            return (
              <g
                key={summary.dimension}
                onMouseEnter={() => setHovered(index)}
                onMouseLeave={() => setHovered((current) => (current === index ? null : current))}
                className="cursor-default"
              >
                {/* 整组留一个透明热区：两根柱子之间与上方空白也能触发悬停。 */}
                <rect x={center - groupWidth / 2} y={top} width={groupWidth} height={plotHeight} fill="transparent" />
                <rect x={center - barWidth - 2} y={top + plotHeight - coverageHeight} width={barWidth} height={coverageHeight} rx={5} fill="#0066ff" />
                <rect x={center + 2} y={top + plotHeight - demandHeight} width={barWidth} height={demandHeight} rx={5} fill="#cbd5e1" />
                {pending > 0 ? (
                  <text x={center} y={top + plotHeight - Math.max(coverageHeight, demandHeight) - 6} textAnchor="middle" className="fill-slate-500 text-[10.5px] tabular-nums">
                    {scheduled > 0 ? `待补 ${pending} · 已排 ${scheduled}` : `待补 ${pending}`}
                  </text>
                ) : null}
                <text x={center} y={height - 10} textAnchor="middle" className="fill-slate-600 text-[11px]">
                  {summary.short}
                </text>
              </g>
            );
          })}
        </svg>
      ) : null}
      {active && hovered !== null ? (
        <div
          role="tooltip"
          className="pointer-events-none absolute top-1 z-10 -translate-x-1/2 rounded-lg bg-slate-900 px-3 py-2 text-[12px] leading-relaxed whitespace-nowrap text-white shadow-lg"
          style={{
            left: `${Math.min(Math.max(left + groupWidth * hovered + groupWidth / 2, 70), Math.max(width - 70, 70))}px`,
          }}
        >
          <div className="font-semibold">{active.label}</div>
          <div className="tabular-nums">我的背景: {active.coverage ?? 0}%</div>
          <div className="tabular-nums">岗位要求占比: {active.demand ?? 0}%</div>
          {active.requirementCount - active.hits > 0 ? (
            <div className="tabular-nums">
              待补 {active.requirementCount - active.hits} 条
              {scheduledByDimension?.get(active.dimension) ? ` · 已排入练习 ${scheduledByDimension.get(active.dimension)} 条` : ""}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/* 综合匹配度变化趋势：按时间正序连成折线，只有 1 个快照时画单点。 */
export function TrendChart({ snapshots }: { snapshots: readonly DiagnosticSnapshot[] }) {
  const [ref, width] = useWidth();
  const height = 240;
  const left = 36;
  const bottom = 30;
  const top = 12;
  const plotWidth = Math.max(0, width - left - 12);
  const plotHeight = height - top - bottom;
  const points = [...snapshots]
    .filter((snapshot) => snapshot.score !== null)
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const scores = points.map((snapshot) => snapshot.score ?? 0);
  const min = Math.max(0, Math.min(...scores, 100) - 10);
  const max = Math.min(100, Math.max(...scores, min + 10) + 5);
  const scaleY = (score: number) => top + plotHeight - ((score - min) / (max - min || 1)) * plotHeight;
  const scaleX = (index: number) => (points.length <= 1 ? left + plotWidth / 2 : left + (plotWidth * index) / (points.length - 1));
  const ticks = [min, Math.round((min + max) / 2), max];
  const line = points.map((snapshot, index) => `${scaleX(index)},${scaleY(snapshot.score ?? 0)}`).join(" ");
  const area = points.length > 1
    ? `M ${scaleX(0)},${top + plotHeight} L ${line.split(" ").join(" L ")} L ${scaleX(points.length - 1)},${top + plotHeight} Z`
    : "";
  const label = (at: string) => new Date(at).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
  return (
    <div ref={ref} className="relative h-64 w-full min-w-0">
      {!points.length ? (
        <p className="m-0 grid h-full place-items-center text-[12.5px] text-slate-400">还没有带匹配度的诊断快照</p>
      ) : width > 0 ? (
        <svg className="h-full w-full" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="综合匹配度变化趋势">
          {ticks.map((tick) => {
            const y = scaleY(tick);
            return (
              <g key={tick}>
                <line x1={left} x2={width - 12} y1={y} y2={y} stroke="rgba(15,23,42,0.05)" />
                <text x={left - 6} y={y + 3.5} textAnchor="end" className="fill-slate-400 text-[10.5px] tabular-nums">{tick}%</text>
              </g>
            );
          })}
          {area ? <path d={area} fill="rgba(0,102,255,0.08)" /> : null}
          {points.length > 1 ? <polyline points={line} fill="none" stroke="#0066ff" strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round" /> : null}
          {points.map((snapshot, index) => (
            <circle key={snapshot.id} cx={scaleX(index)} cy={scaleY(snapshot.score ?? 0)} r={4.5} fill="#ffffff" stroke="#0066ff" strokeWidth={2}>
              <title>{`${label(snapshot.at)} · 综合匹配度 ${snapshot.score}%`}</title>
            </circle>
          ))}
          {points.map((snapshot, index) => (
            <text
              key={`${snapshot.id}-label`}
              x={scaleX(index)}
              y={height - 10}
              textAnchor={index === 0 ? "start" : index === points.length - 1 ? "end" : "middle"}
              className="fill-slate-500 text-[10.5px] tabular-nums"
            >
              {label(snapshot.at)}
            </text>
          ))}
        </svg>
      ) : null}
      {points.length === 1 ? (
        <p className="pointer-events-none absolute inset-x-0 top-1/2 m-0 -translate-y-1/2 text-center text-[12.5px] text-slate-400">
          再运行 1 次诊断即可生成变化趋势
        </p>
      ) : null}
    </div>
  );
}
