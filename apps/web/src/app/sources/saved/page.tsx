"use client";

import { use } from "react";
import SavedPanel from "../../../components/sources/saved-panel";
import SourcesWorkspace from "../../../components/sources/sources-workspace";
import { learningSelection, type LearningSearchParams } from "../../../lib/learning-resources-path";

export default function SavedResourcesPage({ searchParams }: { searchParams: Promise<LearningSearchParams> }) {
  const params = use(searchParams);
  const { roleId, draftId } = learningSelection(params);
  return (
    <SourcesWorkspace
      active="saved"
      roleId={roleId}
      draftId={draftId}
      addRequested={params.add === "1"}
    >
      <SavedPanel />
    </SourcesWorkspace>
  );
}
