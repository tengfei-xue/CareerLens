"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { fetchTaskReminders, taskReminderLink, type TaskReminder } from "../../lib/preferences-api";
import { goalSubject } from "../../lib/goal-label";

export default function TaskReminders({ pathname }: { pathname: string }) {
  const seen = useRef(new Set<string>());
  const [items, setItems] = useState<TaskReminder[]>([]);

  useEffect(() => {
    let controller: AbortController | undefined;
    let timer: number | undefined;
    function stop() {
      controller?.abort();
      window.clearTimeout(timer);
    }
    async function refresh() {
      stop();
      if (document.hidden || pathname === "/settings") return;
      controller = new AbortController();
      const { signal } = controller;
      try {
        const reminders = await fetchTaskReminders(signal);
        if (signal.aborted) return;
        const dismissed = new Set<string>();
        const visible = reminders.filter((item) => {
          const { key, href } = taskReminderLink(item);
          if (!seen.current.has(key) && pathname !== href) return true;
          dismissed.add(key);
          return false;
        });
        seen.current = dismissed;
        setItems(visible);
      } catch {
        if (!signal.aborted) setItems([]);
      } finally {
        if (!signal.aborted) timer = window.setTimeout(refresh, 60000);
      }
    }
    setItems([]);
    void refresh();
    document.addEventListener("visibilitychange", refresh);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [pathname]);

  const reminder = items[0];
  if (!reminder || pathname === "/settings") return null;
  const { key, href, label } = taskReminderLink(reminder);
  if (pathname === href) return null;
  function dismiss() {
    seen.current.add(key);
    setItems((current) => current.slice(1));
  }
  return (
    <div role="status" className="mb-4 flex items-center gap-3 rounded-lg bg-blue-50 px-4 py-2 text-[13px] text-blue-900 print:hidden">
      <span className="min-w-0 flex-1 truncate">{goalSubject(reminder.goal)}</span>
      <Link href={href} onClick={dismiss} className="font-medium text-blue-700 hover:underline">{label}</Link>
      <button type="button" onClick={dismiss} aria-label="关闭任务提醒" className="cursor-pointer rounded p-1 hover:bg-blue-100">
        <X className="size-4" />
      </button>
    </div>
  );
}
