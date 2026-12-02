"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchTaskReminders, type TaskReminder, type TaskReminderKind } from "../lib/preferences-api";
import Icon from "./ui/icon";
import { Panel } from "./ui/page-header";
import { Button } from "./ui/shadcn";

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

  const body = error ? <p className="py-2 m-0 text-ink-muted text-12 leading-[1.6]" role="status">任务提醒暂时无法读取，请稍后刷新页面。</p>
    : items.length ? <ul className="m-0 list-none p-0">
      {items.map((item) => {
        const copy = REMINDER_COPY[item.kind];
        return (
          <li key={`${item.kind}:${item.task_id}`} className="flex items-start gap-3 py-3 border-b border-line last:border-b-0 last:pb-0 first:pt-0">
            <span className="grid place-items-center w-[23px] h-[23px] flex-none rounded-full border border-line bg-paper" aria-hidden="true"><Icon name="file" size={14} /></span>
            <span className="flex-1 min-w-0"><strong className="block text-13 font-(--weight-section) [overflow-wrap:anywhere]">{item.goal}</strong><small className="block mt-1 text-ink-muted text-12 leading-[1.55]">{copy.detail}</small></span>
            <Button variant="secondary" size="sm" asChild><Link href={copy.href(item.task_id)}>{copy.action}</Link></Button>
          </li>
        );
      })}
    </ul>
    : <p className="py-2 m-0 text-ink-muted text-12 leading-[1.6]">当前没有需要处理的任务提醒</p>;

  return (
    <Panel title="任务提醒" headAction={<Link className="inline-flex items-center gap-1 text-12 font-semibold whitespace-nowrap no-underline text-action" href="/research/history">全部准备任务 <Icon name="chevron" size={13} /></Link>}>
      {body}
    </Panel>
  );
}
