import { redirect } from "next/navigation";

/* 旧路由保留为重定向：已有链接和书签指向 /settings/account，
   合并后统一到 /settings?tab=account。 */
export default function AccountRedirect() {
  redirect("/settings?tab=account");
}
