"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchAutomaticLearningResources } from "../lib/learning-resources-api";
import Icon from "./ui/icon";
import { Panel } from "./ui/page-header";

export default function LearningUpdatesOverview() {
  const [newCount, setNewCount] = useState(0);

  useEffect(() => {
    let active = true;
    fetchAutomaticLearningResources()
      .then((value) => { if (active) setNewCount(value.new_count); })
      .catch(() => { if (active) setNewCount(0); });
    return () => { active = false; };
  }, []);

  if (!newCount) return null;

  return (
    <Panel title="学习资料提醒">
      <ul className="decision-list">
        <li className="decision-item">
          <span className="decision-mark" aria-hidden="true"><Icon name="file" size={14} /></span>
          <span className="decision-copy"><strong>自动检查发现 {newCount} 项新的学习资料</strong><small>结果对应最近保存的有效岗位与准备方向。</small></span>
          <Link className="btn btn-secondary btn-sm" href="/sources">查看资料</Link>
        </li>
      </ul>
    </Panel>
  );
}
