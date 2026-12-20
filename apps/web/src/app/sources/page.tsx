"use client";

import { use } from "react";
import DiscoverPanel from "../../components/sources/discover-panel";
import SourcesWorkspace from "../../components/sources/sources-workspace";
import { learningSelection, type LearningSearchParams } from "../../lib/learning-resources-path";

export default function SourcesPage({ searchParams }: { searchParams: Promise<LearningSearchParams> }) {
  const params = use(searchParams);
  const { roleId, draftId, gap } = learningSelection(params);
  return (
    <SourcesWorkspace
      active="discover"
      roleId={roleId}
      draftId={draftId}
      addRequested={params.add === "1"}
    >
      <DiscoverPanel requestedGap={gap} />
    </SourcesWorkspace>
  );
}
