"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchCitationSource } from "../../lib/research-api";
import { Button } from "../ui/shadcn";

type SourceState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; text: string }
  | { status: "error" };

export default function CitationSourcePreview({
  taskId,
  chunkId,
}: {
  taskId: string;
  chunkId: string;
}) {
  const [state, setState] = useState<SourceState>({ status: "idle" });
  const requestRef = useRef<AbortController | null>(null);
  const regionId = `saved-source-${chunkId}`;

  const cancel = useCallback(() => {
    requestRef.current?.abort();
    requestRef.current = null;
  }, []);

  useEffect(() => cancel, [cancel]);

  const load = useCallback(async () => {
    cancel();
    const controller = new AbortController();
    requestRef.current = controller;
    setState({ status: "loading" });
    try {
      const source = await fetchCitationSource(taskId, chunkId, controller.signal);
      if (!controller.signal.aborted) setState({ status: "ready", text: source.text });
    } catch {
      if (!controller.signal.aborted) setState({ status: "error" });
    } finally {
      if (requestRef.current === controller) requestRef.current = null;
    }
  }, [cancel, chunkId, taskId]);

  const close = () => {
    cancel();
    setState({ status: "idle" });
  };

  return (
    <div className="mt-3">
      {state.status === "idle" ? (
        <Button
          variant="secondary"
          size="sm"
          type="button"
          aria-expanded="false"
          aria-controls={regionId}
          onClick={() => void load()}
        >
          查看已保存原文
        </Button>
      ) : null}

      {state.status === "loading" ? (
        <div id={regionId} className="flex items-center gap-2 text-ink-muted text-13" role="status" aria-live="polite">
          <span className="w-3 h-3 rounded-full border-2 border-current border-r-transparent animate-spin" aria-hidden="true" />
          正在读取已保存原文…
        </div>
      ) : null}

      {state.status === "error" ? (
        <div id={regionId} className="block text-danger text-13 [&_p]:m-0 [&_p]:mb-2" role="alert">
          <p>已保存原文暂不可用，且不会改为访问外部链接。</p>
          <Button variant="quiet" size="sm" type="button" onClick={() => void load()}>
            重试
          </Button>
        </div>
      ) : null}

      {state.status === "ready" ? (
        <section id={regionId} aria-label="已保存原文">
          <div className="flex justify-between items-center gap-3 text-ink-muted text-12">
            <span>已保存原文</span>
            <Button variant="quiet" size="sm" type="button" onClick={close}>
              收起
            </Button>
          </div>
          <pre
            className="max-h-[22rem] mt-2 mb-0 p-3 overflow-auto rounded-control bg-surface-row text-ink-secondary font-mono text-12 leading-[1.65] whitespace-pre-wrap [overflow-wrap:anywhere]"
            tabIndex={0}
            aria-label="已保存原文，纯文本内容"
          >
            {state.text}
          </pre>
        </section>
      ) : null}
    </div>
  );
}
