"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchTaskReminders, type TaskReminder, type TaskReminderKind } from "../lib/preferences-api";
import Icon from "./ui/icon";
import { Panel } from "./ui/page-header";

const REMINDER_COPY = {
  questions: { detail: "准备任务需要你补充信息", action: "补充信息", href: (id: string) => `/research/${id}` },
  results: { detail: "准备成果已生成", action: "查看成果", href: (id: string) => `/research/${id}/report` },
  interrupted: { detail: "任务中断，可查看恢复方式", action: "查看恢复", href: (id: string) => `/research/${id}/recovery` },
} satisfies Record<TaskReminderKind, { detail: string; action: string; href: (id: string) => string }>;

export default function TaskRemindersOverview() {
  const [items, setItems] = useState<TaskReminder[]>([]);

  useEffect(() => {
    let active = true;
    fetchTaskReminders()
      .then((value) => { if (active) setItems(value); })
      .catch(() => { if (active) setItems([]); });
    return () => { active = false; };
  }, []);

  if (!items.length) return null;

  return (
    <Panel title="任务提醒" headAction={<Link className="section-link" href="/research/history">全部准备任务 <Icon name="chevron" size={13} /></Link>}>
      <ul className="decision-list">
        {items.map((item) => {
          const copy = REMINDER_COPY[item.kind];
          return (
            <li key={`${item.kind}:${item.task_id}`} className="decision-item">
              <span className="decision-mark" aria-hidden="true"><Icon name="file" size={14} /></span>
              <span className="decision-copy"><strong>{item.goal}</strong><small>{copy.detail}</small></span>
              <Link className="btn btn-secondary btn-sm" href={copy.href(item.task_id)}>{copy.action}</Link>
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
