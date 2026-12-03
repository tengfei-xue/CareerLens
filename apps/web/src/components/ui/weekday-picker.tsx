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

/* Repeat-on-days control as a segmented switch: one neutral track, the selected
   day raised to a white chip. Five active days therefore read as "chosen", not
   as five filled buttons competing with the page's single primary action. */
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
        "inline-flex items-center gap-1 rounded-control bg-surface-muted p-1",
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
              "inline-flex h-9 items-center justify-center rounded-[5px] text-13 outline-none transition-colors",
              stretch ? "flex-1" : "w-8",
              "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-action",
              "disabled:cursor-not-allowed disabled:opacity-50",
              active
                ? "bg-paper font-(--weight-section) text-ink shadow-[0_1px_2px_rgba(24,28,26,0.10)]"
                : "text-ink-muted hover:text-ink",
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
