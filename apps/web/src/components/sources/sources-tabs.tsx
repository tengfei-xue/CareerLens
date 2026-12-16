import Link from "next/link";
import { learningResourcesHref } from "../../lib/learning-resources-path";
import { tabBarGroupClass, tabBarItemClass } from "../ui/segmented";

export default function SourcesTabs({ active, roleId, draftId }: {
  active: "discover" | "saved";
  roleId?: string | null;
  draftId?: string | null;
}) {
  const discoverHref = learningResourcesHref("/sources", roleId ?? "", draftId ?? "");
  const savedHref = learningResourcesHref("/sources/saved", roleId ?? "", draftId ?? "");
  /* 当前页用不可点的 span 承载，页签外观与其他页面完全一致。 */
  return <nav className={`${tabBarGroupClass} border-b border-line-quiet`} aria-label="资料">
    {active === "discover"
      ? <span className={tabBarItemClass(true)} aria-current="page">找资料</span>
      : <Link className={tabBarItemClass(false)} href={discoverHref}>找资料</Link>}
    {active === "saved"
      ? <span className={tabBarItemClass(true)} aria-current="page">我的收藏</span>
      : <Link className={tabBarItemClass(false)} href={savedHref}>我的收藏</Link>}
  </nav>;
}
