"use client";

import { type FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "../components/ui/shadcn/button";
import { TextField } from "../components/ui/form";
import { canSubmitRecoveryTask, normalizeTaskId, saveSessionTaskId } from "../lib/task-session";

export default function RecoveryForm({ busy = false }: { busy?: boolean }) {
  const router = useRouter();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [hydrated, setHydrated] = useState(false);
  useEffect(() => { setHydrated(true); }, []);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!hydrated || busy) return;
    const id = normalizeTaskId(value);
    if (!id) {
      setError("请输入完整的任务 ID。");
      return;
    }
    saveSessionTaskId(id);
    router.push(`/research/${id}`);
  }

  return (
    <form
      className="flex min-w-0 flex-col gap-3"
      onSubmit={submit}
      aria-label="恢复已有任务"
      aria-busy={!hydrated}
      data-hydrated={hydrated ? "true" : "false"}
    >
      <TextField
        id="recovery-task-id"
        label="打开已有任务"
        hint="粘贴任务 ID 查看它的状态和报告。只读取，不会创建或改写任务。"
        value={value}
        maxLength={36}
        autoComplete="off"
        placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
        disabled={!hydrated || busy}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? "recovery-error" : undefined}
        onChange={(event) => { setValue(event.target.value); setError(null); }}
        className="font-mono text-12"
      />
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <Button variant="secondary" type="submit" disabled={!canSubmitRecoveryTask(hydrated, busy, value)}>
          打开任务
        </Button>
      </div>
      {error ? <p id="recovery-error" className="m-0 text-danger text-12" role="alert">{error}</p> : null}
    </form>
  );
}
