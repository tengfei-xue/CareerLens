"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchAutomaticLearningResources } from "../lib/learning-resources-api";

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

  if (error || !newCount) return null;

  return <div className="flex min-w-0 items-center justify-between gap-4 px-5 py-4">
    <div className="min-w-0">
      <strong className="block text-14 leading-[1.45] font-(--weight-control) text-ink">自动检查发现 {newCount} 项新的学习资料</strong>
      <small className="mt-0.5 block text-12 text-ink-muted">对应最近保存的有效岗位与准备方向。</small>
    </div>
    <Link className="flex-none text-13 font-(--weight-control) text-action no-underline hover:underline" href="/sources">查看资料</Link>
  </div>;
}
