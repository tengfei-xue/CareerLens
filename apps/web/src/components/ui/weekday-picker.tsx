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

/* Repeat-on-days control as a segmented week strip: the seven days share one
   container and selected days fill their segment, so the row reads as a single
   control rather than seven loose characters. */
export function WeekdayPicker({
  value,
  onChange,
  label,
  disabled = false,
  stretch = false,
}: {
  value: number[];
  onChange: (next: number[]) => void;
  label: string;
  disabled?: boolean;
  stretch?: boolean;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className={cn(
        "flex items-stretch gap-0.5 rounded-control border border-line-strong bg-surface-muted p-0.5",
        stretch ? "w-full" : "w-fit",
      )}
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
              "inline-flex h-8 min-w-9 flex-1 items-center justify-center rounded-[4px] text-13 tabular-nums outline-none transition-colors",
              "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-action",
              "disabled:cursor-not-allowed disabled:opacity-50",
              active
                ? "bg-paper font-(--weight-section) text-ink shadow-(--shadow-card) ring-1 ring-line"
                : "text-ink-muted hover:bg-paper/60 hover:text-ink",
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
