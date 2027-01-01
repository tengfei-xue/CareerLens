import { useCallback, useEffect, useRef, useState } from "react";
import { fetchPreferences } from "../../../lib/preferences-api";
import {
  clearSetupDraft, matchingFollowups, preparationFields, preparationInput, readSetupDraft,
  saveSetupDraft, submitPreparationDraft, type PreparationFields, type SetupDraft,
} from "../../../lib/preparation-setup";
import {
  fetchPreparationPlan, fetchRolePreparationContext, fetchRoles, PreparationPlanError, RoleApiError,
  type PreparationPlanReceipt, type RolePreparationContext, type RoleRecord,
} from "../../../lib/roles-api";
import { backgroundIsStale } from "../../../lib/task-run-view";

export type PreparationRoute = { roleId: string | null; draftId: string | null; newDraft: boolean };

export function usePreparationDraft({ roleId, draftId, newDraft }: PreparationRoute, toast: (message: string) => void) {
  const [roles, setRoles] = useState<RoleRecord[]>([]);
  const [context, setContext] = useState<RolePreparationContext | null>(null);
  const [original, setOriginal] = useState<PreparationPlanReceipt | null>(null);
  const [mode, setMode] = useState<"saved" | "edited" | "rebased">("edited");
  const [fields, setFields] = useState(() => preparationFields(null));
  const [savedFocus, setSavedFocus] = useState("");
  const [backgroundEnabled, setBackgroundEnabled] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(true);
  const [profileMissing, setProfileMissing] = useState(false);
  const [loadError, setLoadError] = useState<unknown>(null);
  const identity = useRef<SetupDraft["identity"]>(null);
  const epoch = useRef(0);

  const load = useCallback(async () => {
    const current = ++epoch.current;
    setLoading(true);
    setLoadError(null);
    setProfileMissing(false);
    void fetchPreferences().then((preferences) => {
      if (epoch.current !== current) return;
      setSavedFocus(preferences.preparation.global_note.trim());
      setBackgroundEnabled(preferences.privacy.use_personal_background);
    }).catch(() => { if (epoch.current === current) setBackgroundEnabled(null); });
    try {
      const [items, saved] = await Promise.all([
        fetchRoles(), draftId && !newDraft ? fetchPreparationPlan(draftId) : null,
      ]);
      if (epoch.current !== current) return;
      const active = items.filter((item) => !item.archived);
      setRoles(active);
      if (roleId && saved && saved.snapshot.role.id !== roleId) {
        throw new PreparationPlanError("草案与目标岗位不一致，请从准备记录重新打开。");
      }
      const selected = saved?.snapshot.role.id ?? roleId ?? (active.length === 1 ? active[0]!.id : null);
      const local = selected && !saved && !newDraft ? readSetupDraft(selected) : null;
      if (newDraft) clearSetupDraft();
      identity.current = local?.identity ?? null;
      setOriginal(saved);
      setMode(saved && !saved.legacy_focus ? "saved" : "edited");
      setFields(preparationFields(saved, local));
      if (saved?.legacy_focus) toast("这份历史草案的准备重点未能保存，请重新填写后再次保存。");
      const next = selected ? await fetchRolePreparationContext(selected) : null;
      if (epoch.current === current) setContext(next);
    } catch (error) {
      if (epoch.current !== current) return;
      setContext(null);
      if (error instanceof RoleApiError && error.code === "PROFILE_NOT_FOUND") setProfileMissing(true);
      else setLoadError(error);
    } finally {
      if (epoch.current === current) setLoading(false);
    }
  }, [draftId, newDraft, roleId, toast]);

  useEffect(() => {
    void load();
    return () => { epoch.current++; };
  }, [load]);

  const receipt = mode === "saved" ? original : null;
  const stale = mode !== "rebased" && backgroundIsStale(original, context);
  const selectedId = original?.snapshot.role.id ?? roleId ?? (roles.length === 1 ? roles[0]!.id : null);
  const role = roles.find((item) => item.id === selectedId) ?? context?.role ?? null;
  const followups = context ? matchingFollowups(original, context.role) : {};
  const allowMemory = receipt ? receipt.snapshot.privacy?.use_personal_background !== false : backgroundEnabled !== false;

  function edit(changes: Partial<PreparationFields>) {
    setFields((previous) => ({ ...previous, ...changes }));
    setMode((current) => current === "saved" ? "edited" : current);
  }

  async function ensureDraft(): Promise<PreparationPlanReceipt | null> {
    if (!context || !role || stale) return null;
    if (receipt) return receipt;
    const current = epoch.current;
    const input = preparationInput(context, allowMemory ? fields : { ...fields, memory: [] }, followups);
    const draft = { roleId: role.id, selected: fields.deliverables, duration: fields.timeBudgetSeconds,
      memoryReferences: input.memory_references ?? [] };
    const saved = await submitPreparationDraft(input, identity.current, (next) => {
      if (current !== epoch.current) return;
      identity.current = next;
      saveSetupDraft({ ...draft, identity: next, draftId: null });
    });
    if (current !== epoch.current) return null;
    setOriginal(saved);
    setMode("saved");
    const updated = preparationFields(saved);
    setFields(updated);
    saveSetupDraft({ ...draft, identity: null, draftId: saved.id, memoryReferences: updated.memory });
    window.history.replaceState(null, "", `/research/new?draftId=${encodeURIComponent(saved.id)}`);
    return saved;
  }

  return {
    roles, context, selectedId, role, original, receipt, fields, savedFocus, allowMemory, backgroundEnabled,
    followupCount: followups.followup_answers?.length ?? 0, profileMissing, stale, loading, loadError,
    load, edit, rebase: () => setMode("rebased"), ensureDraft,
  };
}
