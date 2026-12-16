"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { tabBarGroupClass, tabBarItemClass } from "../ui/segmented";

export const SETTINGS_SECTIONS = [
  { id: "preferences", label: "使用偏好" },
  { id: "privacy", label: "数据与隐私" },
  { id: "account", label: "账户与身份" },
] as const;

export default function SettingsNav() {
  const pathname = usePathname();
  // /settings and /settings/preferences are the same page; both must light the
  // first tab, otherwise opening settings shows no selected section at all.
  const active = (id: string) => pathname === "/settings/" + id || (id === "preferences" && pathname === "/settings");
  // Every section is its own page. The previous version stacked all three on
  // one 2300px page and used anchors, so the tabs looked like a switch but
  // only scrolled — a reader could not tell where one section ended.
  const destination = (id: string) => "/settings/" + id;

  return (
    /* 与目标岗位、我的资料使用同一种页签：同一个功能不换第三套外观。 */
    <nav className={tabBarGroupClass} aria-label="设置分类">
      {SETTINGS_SECTIONS.map((item) => (
        <Link
          key={item.id}
          href={destination(item.id)}
          aria-current={active(item.id) ? "page" : undefined}
          className={tabBarItemClass(active(item.id))}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
