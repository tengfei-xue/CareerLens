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

/* A week strip, not a row of buttons: the seven days share one frame so the
   control reads as a calendar row. Selected days take the same tint used by the
   preparation calendar below, which keeps one green in the whole page. */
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
      className="inline-flex overflow-hidden rounded-control border border-line-strong bg-paper"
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
              "h-(--control-h) w-11 border-l border-line-quiet text-13 tabular-nums outline-none transition-colors first:border-l-0",
              "focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/40 focus-visible:ring-inset",
              "disabled:cursor-not-allowed disabled:text-ink-muted/50",
              active
                ? "bg-action-tint font-(--weight-section) text-action-text hover:bg-action-tint-strong"
                : "bg-paper text-ink-muted hover:bg-surface-muted hover:text-ink-secondary",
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
