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

  return <section aria-label="学习资料提醒" className="border-t border-line py-4">
    <strong className="block text-13 leading-[1.45] font-(--weight-section)">自动检查发现 {newCount} 项新的学习资料</strong>
    <div className="mt-1 flex items-center justify-between gap-3">
      <small className="text-12 text-ink-muted">对应最近保存的有效岗位与准备方向。</small>
      <Link className="flex-none text-12 font-semibold text-action no-underline hover:underline" href="/sources">查看资料</Link>
    </div>
  </section>;
}
