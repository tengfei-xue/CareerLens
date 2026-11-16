import type { Metadata } from "next";
import AppShell from "../components/shell/app-shell";
import "./globals.css";

export const metadata: Metadata = {
  title: "CR · Personal Agent",
  description: "CR 面试全流程个人工作区",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
