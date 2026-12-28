import type { Metadata } from "next";
import type { ReactNode } from "react";
import "../styles/workbench.css";

export const metadata: Metadata = {
  title: "AI 口播工作台 · LINK",
  description: "全领域个人 IP 口播稿创作与对标博主架构拆解工作台",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
