import { redirect } from "next/navigation";

/* 「我的经历」已并入「我的背景」：侧栏不再单列入口，旧的链接与书签统一落到背景页。 */
export default function MemoryRedirectPage() {
  redirect("/profile?tab=memory");
}
