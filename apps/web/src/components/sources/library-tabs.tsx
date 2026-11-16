import Link from "next/link";

export default function LibraryTabs({ saved = false }: { saved?: boolean }) {
  return <nav className="tabs" aria-label="学习资料">
    <Link className="tab" href="/sources" aria-current={!saved ? "page" : undefined}>系统查找</Link>
    <Link className="tab" href="/sources/saved" aria-current={saved ? "page" : undefined}>我的收藏</Link>
  </nav>;
}
