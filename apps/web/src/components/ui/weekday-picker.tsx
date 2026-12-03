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

/* The week as one full-width row rather than seven detached squares: each day
   states whether it is a practice day and how long it runs, so the chosen
   rhythm is legible without a solid block competing with the primary action. */
export function WeekdayPicker({
  value,
  onChange,
  label,
  minutesPerDay,
  disabled = false,
}: {
  value: number[];
  onChange: (next: number[]) => void;
  label: string;
  minutesPerDay?: number;
  disabled?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className="grid grid-cols-7 gap-px overflow-hidden rounded-control border border-line-strong bg-line-quiet">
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
              "flex min-w-0 flex-col items-start gap-0.5 border-0 px-3 py-2 text-left outline-none transition-colors",
              "focus-visible:relative focus-visible:z-10 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-action",
              "disabled:cursor-not-allowed disabled:opacity-50",
              active
                ? "bg-action-tint hover:bg-action-tint-strong"
                : "bg-paper hover:bg-surface-muted",
            )}
            onClick={() =>
              onChange(
                active
                  ? value.filter((day) => day !== weekday.day)
                  : [...value, weekday.day].sort((a, b) => a - b),
              )
            }
          >
            <span className={cn("text-13", active ? "font-(--weight-section) text-action-text" : "text-ink-secondary")}>
              {weekday.name}
            </span>
            <span className={cn("whitespace-nowrap text-11 tabular-nums", active ? "text-action-text" : "text-ink-muted")}>
              {active ? (minutesPerDay ? `${minutesPerDay} 分钟` : "练习") : "休息"}
            </span>
          </button>
        );
      })}
    </div>
  );
}
