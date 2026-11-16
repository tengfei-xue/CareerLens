import PreparationSetup from "./preparation-setup";

export default async function NewPreparationPage({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const roleId = typeof query.roleId === "string" ? query.roleId : null;
  const draftId = typeof query.draftId === "string" ? query.draftId : null;
  const newDraft = query.new === "1";
  return <PreparationSetup key={`${roleId}:${draftId}:${newDraft}`} roleId={roleId} draftId={draftId} newDraft={newDraft} />;
}
