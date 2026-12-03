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

/* Repeat-on-days control drawn as one continuous week strip: seven equal cells
   inside a single border, separated by hairlines. A selected day is tinted, not
   filled solid, so five selected days do not read as a heavier block than the
   primary button on the page. */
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
      className="inline-flex h-(--control-h) overflow-hidden rounded-control border border-line-strong bg-paper"
    >
      {WEEKDAYS.map((weekday, index) => {
        const active = value.includes(weekday.day);
        return (
          <button
            key={weekday.day}
            type="button"
            disabled={disabled}
            aria-pressed={active}
            aria-label={`${weekday.name}${active ? "，练习日" : "，休息日"}`}
            className={cn(
              "relative inline-flex w-10 items-center justify-center border-0 bg-transparent p-0 text-13 tabular-nums outline-none transition-colors",
              "focus-visible:z-10 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-action",
              "disabled:cursor-not-allowed disabled:text-ink-muted/50",
              index > 0 && "border-l border-line-quiet",
              active
                ? "bg-action-tint-strong font-(--weight-section) text-action-text hover:bg-action-tint"
                : "text-ink-muted hover:bg-surface-row hover:text-ink",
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
