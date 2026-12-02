"use client";

import { useEffect, useState } from "react";
import type { ResearchReport } from "../../lib/research-api";
import { previousPreparationTaskId } from "../../lib/preparation-lineage";
import { fetchPreparationPlan } from "../../lib/roles-api";
import Link from "./task-history-link";
import { Button } from "../ui/shadcn";

export default function PreviousReportLink({ taskId, report }: { taskId: string; report: ResearchReport }) {
  const draftId = report.body_json.preparation?.draft_id;
  const [previousTaskId, setPreviousTaskId] = useState<string | null>(null);

  useEffect(() => {
    setPreviousTaskId(null);
    if (!draftId || report.body_json.adapter !== "deepseek-strict-preparation-report-v5") return;
    let active = true;
    void fetchPreparationPlan(draftId).then((plan) => {
      if (active) setPreviousTaskId(previousPreparationTaskId(plan, taskId));
    }).catch(() => {
      if (active) setPreviousTaskId(null);
    });
    return () => { active = false; };
  }, [draftId, report.body_json.adapter, taskId]);

  return previousTaskId
    ? <Button variant="secondary" asChild><Link href={`/research/${previousTaskId}/report`}>查看首版报告</Link></Button>
    : null;
}
