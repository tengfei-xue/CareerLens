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

/* Repeat-on-days control, the shape people already know from calendar apps:
   seven round day chips on one baseline. Selected days are filled with the same
   green used by the preparation calendar, so the two read as one system. */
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
    <div role="group" aria-label={label} className="flex items-center gap-1.5">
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
              "size-9 rounded-full border text-13 tabular-nums outline-none transition-colors",
              "focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/40",
              "disabled:cursor-not-allowed disabled:border-line-quiet disabled:text-ink-muted/50",
              active
                ? "border-action bg-action font-(--weight-control) text-white hover:bg-action-hover"
                : "border-line-strong bg-paper text-ink-secondary hover:border-ink-muted hover:text-ink",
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
