"use client";

import { cn } from "./lib/utils";

const WEEKDAYS = [
  { day: 1, label: "一", name: "周一" },
  { day: 2, label: "二", name: "周二" },
  { day: 3, label: "三", name: "周三" },
  { day: 4, label: "四", name: "周四" },
  { day: 5, label: "五", name: "周五" },
  { day: 6, label: "六", name: "周六" },
  { day: 7, label: "日", name: "周日" },
] as const;

/* One week strip instead of seven detached squares: the days read as a single
   rhythm, and a chosen day is marked by a tinted cell plus accent text rather
   than a solid block that competes with the page's primary action. */
export function WeekdayPicker({
  value,
  onChange,
  label,
  disabled = false,
}: {
  value: number[];
  onChange: (next: number[]) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex flex-wrap gap-px overflow-hidden rounded-control border border-line-strong bg-line-quiet p-px"
    >
      {WEEKDAYS.map((weekday) => {
        const active = value.includes(weekday.day);
        return (
          <button
            key={weekday.day}
            type="button"
            disabled={disabled}
            aria-pressed={active}
            aria-label={`${weekday.name}${active ? "，练习日" : "，休息日"}`}
            className={cn(
              "relative inline-flex h-10 min-w-11 items-center justify-center border-0 px-2 text-13 outline-none transition-colors",
              "focus-visible:relative focus-visible:z-10 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-action",
              "disabled:cursor-not-allowed disabled:opacity-50",
              active
                ? "bg-action-tint font-(--weight-section) text-action-text hover:bg-action-tint-strong"
                : "bg-paper text-ink-muted hover:bg-surface-muted hover:text-ink",
            )}
            onClick={() =>
              onChange(
                active
                  ? value.filter((day) => day !== weekday.day)
                  : [...value, weekday.day].sort((a, b) => a - b),
              )
            }
          >
            {weekday.label}
          </button>
        );
      })}
    </div>
  );
}
