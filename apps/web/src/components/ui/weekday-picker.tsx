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

/* One connected week strip: seven equal segments in a single frame.
   Selected days take a tinted fill plus a bottom accent rule, so a five-day
   week reads at a glance while the primary button keeps the only solid accent. */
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
      className="grid w-full grid-cols-7 overflow-hidden rounded-control border border-line-strong bg-paper"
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
              "relative inline-flex h-10 min-w-0 items-center justify-center text-13 outline-none transition-colors",
              index > 0 && "border-l border-line-quiet",
              "focus-visible:z-10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-action",
              "disabled:cursor-not-allowed disabled:opacity-50",
              active
                ? "bg-action-tint font-(--weight-section) text-action-text after:absolute after:inset-x-0 after:bottom-0 after:h-[2px] after:bg-action"
                : "text-ink-muted hover:bg-surface-soft hover:text-ink",
            )}
            onClick={() =>
              onChange(
                active
                  ? value.filter((day) => day !== weekday.day)
                  : [...value, weekday.day].sort((a, b) => a - b),
              )
            }
          >
            周{weekday.label}
          </button>
        );
      })}
    </div>
  );
}
