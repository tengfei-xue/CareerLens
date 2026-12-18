"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type HomeResource<T> = {
  data: T | null;
  loading: boolean;
  failed: boolean;
  reload: () => void;
  setData: (value: T) => void;
};

/* 首页每个模块各读各的数据：谁还在读、谁失败了、谁要重试互不影响，
   一块读不到不会把整页换成报错。 */
export function useHomeResource<T>(load: (signal: AbortSignal) => Promise<T>): HomeResource<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const loadRef = useRef(load);
  useEffect(() => { loadRef.current = load; });

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setFailed(false);
    loadRef.current(controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setData(value);
        setLoading(false);
        setFailed(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setLoading(false);
        setFailed(true);
      });
    return () => controller.abort();
  }, [attempt]);

  const reload = useCallback(() => setAttempt((value) => value + 1), []);
  return { data, loading, failed, reload, setData };
}
