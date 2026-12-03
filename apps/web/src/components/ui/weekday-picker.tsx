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

/* One calendar row: seven equal day chips with a single selected state.
   Selected days take a tinted fill and accent border, so a five-day week
   reads at a glance while the primary button keeps the only solid accent. */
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
      className="grid w-full grid-cols-7 gap-1.5"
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
              "inline-flex h-9 min-w-0 items-center justify-center rounded-control border text-13 outline-none transition-colors",
              "focus-visible:z-10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action",
              "disabled:cursor-not-allowed disabled:opacity-50",
              active
                ? "border-action/35 bg-action-tint font-(--weight-section) text-action-text"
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
