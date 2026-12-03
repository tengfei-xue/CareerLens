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

/* Repeat-on-days control: seven standalone circular day toggles. No outer frame
   and no separators, so the group reads as a row of choices rather than a table
   cell row. Selection is a light brand tint, not a solid fill, so five active
   days stay quieter than the page's single primary action. */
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
      className="flex items-center gap-1"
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
              "inline-flex size-8 items-center justify-center rounded-full text-13 outline-none transition-colors",
              "focus-visible:ring-2 focus-visible:ring-action focus-visible:ring-offset-1 focus-visible:ring-offset-paper",
              "disabled:cursor-not-allowed disabled:opacity-50",
              active
                ? "bg-action-tint-strong font-(--weight-section) text-action-text hover:bg-action-tint"
                : "bg-transparent text-ink-muted hover:bg-surface-row hover:text-ink",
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
