"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchCitationSource } from "../../lib/research-api";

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
    <div className={`citation-source ${state.status}`}>
      {state.status === "idle" ? (
        <button
          className="btn btn-secondary btn-sm"
          type="button"
          aria-expanded="false"
          aria-controls={regionId}
          onClick={() => void load()}
        >
          查看已保存原文
        </button>
      ) : null}

      {state.status === "loading" ? (
        <div id={regionId} className="citation-source-status" role="status" aria-live="polite">
          <span className="spinner" aria-hidden="true" />
          正在读取已保存原文…
        </div>
      ) : null}

      {state.status === "error" ? (
        <div id={regionId} className="citation-source-status error" role="alert">
          <p>已保存原文暂不可用，且不会改为访问外部链接。</p>
          <button className="btn btn-quiet btn-sm" type="button" onClick={() => void load()}>
            重试
          </button>
        </div>
      ) : null}

      {state.status === "ready" ? (
        <section id={regionId} aria-label="已保存原文">
          <div className="citation-source-head">
            <span>已保存原文</span>
            <button className="btn btn-quiet btn-sm" type="button" onClick={close}>
              收起
            </button>
          </div>
          <pre
            className="citation-source-text"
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
