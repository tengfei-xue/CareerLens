import type { Metadata } from "next";
import SiteHeader from "./site-header";
import "./globals.css";

export const metadata: Metadata = { title: "CR · Personal Agent", description: "CR 本地工作区" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body><SiteHeader />{children}</body></html>;
}
