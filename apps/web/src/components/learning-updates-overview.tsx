"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchAutomaticLearningResources } from "../lib/learning-resources-api";
import Icon from "./ui/icon";
import { Panel } from "./ui/page-header";
import { Button } from "./ui/shadcn";

export default function LearningUpdatesOverview() {
  const [newCount, setNewCount] = useState(0);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    fetchAutomaticLearningResources()
      .then((value) => { if (active) { setNewCount(value.new_count); setError(false); } })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, []);

  if (error) {
    return <Panel title="学习资料提醒"><p className="py-2 m-0 text-ink-muted text-12 leading-[1.6]" role="status">学习资料提醒暂时无法读取，请稍后刷新页面。</p></Panel>;
  }
  if (!newCount) {
    return <Panel title="学习资料提醒"><p className="py-2 m-0 text-ink-muted text-12 leading-[1.6]">当前没有新的学习资料</p></Panel>;
  }

  return (
    <Panel title="学习资料提醒">
      <ul className="m-0 list-none p-0">
        <li className="flex items-start gap-3 py-3 border-b border-line last:border-b-0 last:pb-0 first:pt-0">
          <span className="grid place-items-center w-[23px] h-[23px] flex-none rounded-full border border-line bg-paper" aria-hidden="true"><Icon name="file" size={14} /></span>
          <span className="flex-1 min-w-0"><strong className="block text-13 font-(--weight-section) [overflow-wrap:anywhere]">自动检查发现 {newCount} 项新的学习资料</strong><small className="block mt-1 text-ink-muted text-12 leading-[1.55]">结果对应最近保存的有效岗位与准备方向。</small></span>
          <Button variant="secondary" size="sm" asChild><Link href="/sources">查看资料</Link></Button>
        </li>
      </ul>
    </Panel>
  );
}
