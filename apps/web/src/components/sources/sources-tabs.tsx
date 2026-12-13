import Link from "next/link";
import { learningResourcesHref } from "../../lib/learning-resources-path";

export default function SourcesTabs({ active, roleId, draftId }: {
  active: "discover" | "saved";
  roleId?: string | null;
  draftId?: string | null;
}) {
  const discoverHref = learningResourcesHref("/sources", roleId ?? "", draftId ?? "");
  const savedHref = learningResourcesHref("/sources/saved", roleId ?? "", draftId ?? "");
  const link = "relative -mb-px inline-flex min-h-10 items-center border-b-2 px-0.5 text-13 no-underline transition-colors";
  const current = `${link} border-action font-(--weight-control) text-ink`;
  const rest = `${link} border-transparent text-ink-muted hover:text-ink`;
  return <nav className="flex min-w-0 items-center gap-7 border-b border-line-quiet" aria-label="资料">
    {active === "discover"
      ? <span className={current} aria-current="page">找资料</span>
      : <Link className={rest} href={discoverHref}>找资料</Link>}
    {active === "saved"
      ? <span className={current} aria-current="page">我的收藏</span>
      : <Link className={rest} href={savedHref}>我的收藏</Link>}
  </nav>;
}
