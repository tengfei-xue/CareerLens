"use client";

import { Suspense } from "react";
import SettingsWorkspace from "../../components/settings/settings-workspace";

/* useSearchParams 在客户端渲染，需要 Suspense 包裹，否则静态预渲染会报错。 */
export default function SettingsPage() {
  return (
    <Suspense fallback={<div className="mx-auto w-full max-w-[1040px] px-6 pb-16 pt-9 sm:px-8" aria-busy="true" />}>
      <SettingsWorkspace />
    </Suspense>
  );
}
