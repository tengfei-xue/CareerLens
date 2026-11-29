"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchAutomaticLearningResources } from "../lib/learning-resources-api";
import Icon from "./ui/icon";
import { Panel } from "./ui/page-header";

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
    return <Panel title="学习资料提醒"><p className="panel-empty" role="status">学习资料提醒暂时无法读取，请稍后刷新页面。</p></Panel>;
  }
  if (!newCount) {
    return <Panel title="学习资料提醒"><p className="panel-empty">当前没有新的学习资料</p></Panel>;
  }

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
