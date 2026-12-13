import type { Metadata } from "next";
import type { ReactNode } from "react";
import "../styles/workbench.css";

export const metadata: Metadata = {
  title: "留学文稿工作台 · LINK",
  description: "基于小Lin说底层架构与官网实时核验的留学口播文稿工作台预览版",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
