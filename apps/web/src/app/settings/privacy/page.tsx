import { redirect } from "next/navigation";

/* 旧路由保留为重定向：导出、授权记录与删除能力已并入「账户与隐私」Tab，
   已有链接和书签指向 /settings/privacy 的不再失效。 */
export default function PrivacyRedirect() {
  redirect("/settings?tab=account");
}
