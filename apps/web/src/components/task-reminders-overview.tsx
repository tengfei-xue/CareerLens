"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchTaskReminders, type TaskReminder, type TaskReminderKind } from "../lib/preferences-api";

const REMINDER_COPY = {
  questions: { detail: "准备任务需要你补充信息", action: "补充信息", href: (id: string) => `/research/${id}` },
  results: { detail: "准备成果已生成", action: "查看成果", href: (id: string) => `/research/${id}/report` },
  interrupted: { detail: "任务中断，可查看恢复方式", action: "查看恢复", href: (id: string) => `/research/${id}/recovery` },
} satisfies Record<TaskReminderKind, { detail: string; action: string; href: (id: string) => string }>;

export default function TaskRemindersOverview() {
  const [items, setItems] = useState<TaskReminder[]>([]);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    fetchTaskReminders()
      .then((value) => { if (active) { setItems(value); setError(false); } })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, []);

  if (error || !items.length) return null;

  const body = <ul className="m-0 list-none divide-y divide-line-quiet p-0">
      {items.map((item) => {
        const copy = REMINDER_COPY[item.kind];
        return (
          <li key={`${item.kind}:${item.task_id}`} className="py-3">
            <strong className="block text-13 leading-[1.45] font-(--weight-section) [overflow-wrap:anywhere]">{item.goal}</strong>
            <div className="mt-1 flex items-center justify-between gap-3">
              <small className="text-12 text-ink-muted">{copy.detail}</small>
              <Link className="flex-none text-12 font-semibold text-action no-underline hover:underline" href={copy.href(item.task_id)}>{copy.action}</Link>
            </div>
          </li>
        );
      })}
    </ul>;

  return <section className="border-t border-line pt-4" aria-label="任务提醒">
    <h2 className="m-0 mb-1 text-13 font-(--weight-section) text-ink">任务提醒</h2>
    {body}
  </section>;
}
