"use client";

import Link from "next/link";
import { ArrowRight, CheckCircle2, Circle, CircleDot } from "lucide-react";
import { Button } from "../ui/shadcn";
import { ErrorNotice, Skeleton } from "../ui/states";
import { cn } from "../ui/lib/utils";
import type { NextAction } from "../../lib/home-workspace";
import { BTN_PRIMARY, HERO_SURFACE } from "./home-surface";
import { spaceActivatesLink } from "./space-activates-link";

export type HomeTrackStep = {
  key: string;
  label: string;
  href: string;
  /* ahead：这一步已经有内容，但流程还卡在更靠前的一步，轮不到它。 */
  status: "done" | "current" | "ahead" | "todo";
};

/* 「下一步」是全页唯一的视觉重心：状态胶囊 + 大标题 + 一句说明 + 一个主蓝按钮。
   数据读不到时如实显示读取失败，不拿一个可能已经完成的步骤来顶替。 */
export default function HomeNextAction({
  action,
  track,
  loading,
  failed,
  onRetry,
}: {
  action: NextAction | null;
  track: HomeTrackStep[];
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
}) {
  const stage = track.findIndex((step) => step.status === "current");
  const stageLabel = stage < 0
    ? track.every((step) => step.status === "done") ? "全部完成" : "待开始"
    : `${stage + 1} / ${track.length} ${track[stage]!.label}`;
  return (
    <section aria-labelledby="home-next-title" className={`${HERO_SURFACE} p-5 sm:p-6`}>
      {action ? (
        <>
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
            <div className="min-w-0 space-y-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11.5px] font-medium ring-1",
                    action.kind === "confirm"
                      ? "bg-amber-50 text-amber-700 ring-amber-500/20"
                      : "bg-blue-50 text-[#0066ff] ring-blue-500/20",
                  )}
                >
                  <span
                    aria-hidden="true"
                    className={cn(
                      "size-1.5 rounded-full",
                      action.kind === "confirm" ? "bg-amber-500" : "bg-[#0066ff]",
                    )}
                  />
                  {action.tag}
                </span>
                {action.meta ? (
                  <span className="text-[12px] text-slate-400 tabular-nums">{action.meta}</span>
                ) : null}
              </div>
              <div>
                <h2
                  id="home-next-title"
                  className="m-0 text-[20px] leading-snug font-semibold tracking-[-0.02em] text-slate-900 sm:text-[22px] [overflow-wrap:anywhere]"
                >
                  {action.title}
                </h2>
                <p className="m-0 mt-1 max-w-[540px] text-[13.5px] leading-relaxed text-slate-600">
                  {action.note}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-3 pt-1">
                <Link
                  href={action.primary.href}
                  onKeyDown={spaceActivatesLink}
                  className={`${BTN_PRIMARY} h-9 px-4 text-[13px] font-medium no-underline`}
                >
                  {action.primary.label}
                  <ArrowRight className="size-3.5" />
                </Link>
                {action.secondary ? (
                  <Link
                    href={action.secondary.href}
                    onKeyDown={spaceActivatesLink}
                    className="inline-flex h-9 items-center gap-1.5 rounded-lg px-3 text-[13px] font-medium text-slate-600 no-underline transition-colors hover:bg-slate-900/[0.04] hover:text-slate-900"
                  >
                    {action.secondary.label}
                  </Link>
                ) : null}
              </div>
            </div>
            <div className="hidden shrink-0 flex-col items-end justify-between self-stretch sm:flex">
              <div className="rounded-xl bg-white/80 px-2.5 py-1.5 text-right ring-1 ring-slate-900/[0.06]">
                <div className="text-[10.5px] font-medium text-slate-400">当前阶段</div>
                <div className="mt-0.5 text-[12.5px] font-semibold text-slate-800 tabular-nums">{stageLabel}</div>
              </div>
            </div>
          </div>

          {/* 四步进度轨道：整项可点，状态全部来自真实数据。 */}
          <div className="mt-5 grid grid-cols-2 gap-2 border-t border-slate-900/[0.06] pt-4 text-[11.5px] sm:grid-cols-4">
            {track.map((step) => (
              <Link
                key={step.key}
                href={step.href}
                onKeyDown={spaceActivatesLink}
                aria-current={step.status === "current" ? "step" : undefined}
                className={cn(
                  "flex min-w-0 items-center gap-1.5 no-underline transition-colors hover:text-[#0066ff]",
                  step.status === "done" && "text-slate-600",
                  step.status === "current" && "font-semibold text-slate-900",
                  step.status === "ahead" && "text-slate-500",
                  step.status === "todo" && "text-slate-400",
                )}
              >
                {step.status === "done" ? <CheckCircle2 className="size-3.5 shrink-0 text-emerald-500" /> : null}
                {step.status === "current" ? <CircleDot className="size-3.5 shrink-0 text-[#0066ff]" /> : null}
                {/* 已经排了练习但流程还没走到这一步：空心圈加一句说明，不给绿勾。 */}
                {step.status === "ahead" ? <Circle className="size-3.5 shrink-0 text-slate-300" /> : null}
                {step.status === "todo" ? <Circle className="size-3.5 shrink-0" /> : null}
                <span className={cn("truncate", step.status !== "todo" && step.status !== "ahead" && "font-medium")}>{step.label}</span>
                <span className="sr-only">
                  {step.status === "done"
                    ? "（已完成）"
                    : step.status === "current"
                      ? "（当前步骤）"
                      : step.status === "ahead"
                        ? "（已有练习，先完成前面的步骤）"
                        : "（未开始）"}
                </span>
              </Link>
            ))}
          </div>
          {action.more > 0 ? (
            <p className="m-0 mt-3 text-[12px] text-slate-400">
              另有 {action.more} 项待处理，
              <Link className="text-[#0066ff] no-underline hover:underline" href="/research/history">
                去准备记录查看
              </Link>
              。
            </p>
          ) : null}
        </>
      ) : null}
      {!action && loading ? (
        <div role="status" aria-live="polite" aria-label="正在读取下一步" className="grid gap-2.5">
          <Skeleton className="h-5 w-24 rounded-full" />
          <Skeleton className="h-7 w-[52%]" />
          <Skeleton className="h-3.5 w-[68%]" />
          <Skeleton className="mt-2 h-9 w-32 rounded-lg" />
        </div>
      ) : null}
      {!action && !loading && failed ? (
        <>
          <h2 id="home-next-title" className="m-0 text-[17px] font-semibold text-slate-900">
            下一步暂时读不到
          </h2>
          {/* 失败态统一用 ErrorNotice：全站同一套底色与措辞，读屏也能立刻认出这是错误。 */}
          <ErrorNotice actions={<Button variant="secondary" size="sm" type="button" onClick={onRetry}>重新读取</Button>}>
            准备任务或练习安排没有读取成功，其他区块不受影响。
          </ErrorNotice>
        </>
      ) : null}
    </section>
  );
}
