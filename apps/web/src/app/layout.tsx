import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = { title: "CR · Personal Agent", description: "CR 本地工作区" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
