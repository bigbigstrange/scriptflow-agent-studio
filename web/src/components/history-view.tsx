"use client";

import { useState } from "react";
import { ARCHITECTURES, COUNTRIES_AND_SCHOOLS, type HistoryScript } from "@/data/preview-data";
import type { StylePackMeta } from "@/lib/api-client";
import { analyzeScriptRedlines } from "@/lib/redline-checker";

interface HistoryViewProps {
  onDelete?: (script: HistoryScript) => void | Promise<void>;
  scripts: HistoryScript[];
  stylePacks?: StylePackMeta[];
  onNew: () => void;
  onEdit: (script: HistoryScript) => void;
  onNotify: (message: string) => void;
}

export function HistoryView({ scripts, stylePacks = [], onNew, onEdit, onNotify, onDelete }: HistoryViewProps) {
  const [keyword, setKeyword] = useState("");
  const [stylePackFilter, setStylePackFilter] = useState("");
  const [architectureId, setArchitectureId] = useState("");
  const [status, setStatus] = useState("");
  const query = keyword.trim().toLowerCase();

  const allArchMap = new Map<string, string>(ARCHITECTURES.map(a => [a.id, a.name]));
  for (const pack of stylePacks) {
    for (const arch of pack.architectures) {
      allArchMap.set(arch.id, arch.name);
    }
  }
  const archFilterOptions = Array.from(allArchMap.entries());

  const rows = scripts.map(script => {
    const body = script.paragraphs.map(p => p.text).join("\n\n");
    const packId = script.stylePackId || "xiaolin";
    const matchedPack = stylePacks.find(p => p.pack_id === packId);
    const report = analyzeScriptRedlines(body, script.title, matchedPack ? {
      style_pack: {
        pack_id: matchedPack.pack_id,
        display_name: matchedPack.display_name,
        format_type: matchedPack.format_type,
        is_default: matchedPack.is_default,
        length_policy: matchedPack.length_policy,
        forbidden_identity_terms: matchedPack.forbidden_identity_terms,
        transition_slots: matchedPack.transition_slots,
      },
    } : undefined);
    const stylePackLabel = matchedPack?.short_name
      || (script.stylePackName ? script.stylePackName.split("｜")[0].trim() : "")
      || (packId === "xiaolin" ? "小Lin说" : packId);
    return {
      script, body, score: report.overallScore, statusLabel: report.passed ? "质检通过" : "待优化",
      stylePackId: packId,
      stylePackLabel,
      country: COUNTRIES_AND_SCHOOLS.find(c => c.id === script.country)?.name || script.country || "—",
      architecture: allArchMap.get(script.architectureId) || script.architectureId,
    };
  }).filter(row =>
    (!stylePackFilter || row.stylePackId === stylePackFilter) &&
    (!architectureId || row.script.architectureId === architectureId) &&
    (!status || row.statusLabel === status) &&
    [row.script.title, row.country, row.stylePackLabel, row.architecture, row.body].some(value => value.toLowerCase().includes(query))
  );

  function exportMarkdown(script: HistoryScript) {
    const markdown = ["# " + script.title, ...script.paragraphs.map(p => "## " + p.label + "\n\n" + p.text)].join("\n\n");
    const url = URL.createObjectURL(new Blob([markdown], { type: "text/markdown;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = (script.title.trim() || "留学文稿").replace(/[<>:"/\\|?*]/g, "_") + ".md";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    onNotify("已导出 Markdown 文稿");
  }

  return <section className="wb-history">
    <header className="wb-chips" style={{ justifyContent: "space-between" }}>
      <h1>历史文稿</h1>
      <button className="wb-primary" onClick={onNew}>＋ 新建文稿</button>
    </header>
    <div className="wb-filter">
      <input type="search" aria-label="搜索文稿" placeholder="搜索文稿关键词" value={keyword}
        onChange={event => setKeyword(event.target.value)} />
      {stylePacks.length > 0 && (
        <select aria-label="对标博主风格" value={stylePackFilter} onChange={event => setStylePackFilter(event.target.value)}>
          <option value="">全部博主风格</option>
          {stylePacks.map(p => <option key={p.pack_id} value={p.pack_id}>{p.short_name || p.display_name}</option>)}
        </select>
      )}
      <select aria-label="主干架构" value={architectureId} onChange={event => setArchitectureId(event.target.value)}>
        <option value="">全部架构</option>
        {archFilterOptions.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select>
      <select aria-label="红线状态" value={status} onChange={event => setStatus(event.target.value)}>
        <option value="">全部状态</option><option>质检通过</option><option>待优化</option>
      </select>
      <span role="status" style={{ marginLeft: "auto" }}>共 {rows.length} 篇</span>
    </div>
    <div className="wb-table-wrap">
      <table className="wb-table" aria-label="历史文稿">
        <thead><tr>{["文稿标题", "博主风格", "国家/地区", "架构", "质检", "更新时间", "操作"].map(label =>
          <th key={label} scope="col" style={{ whiteSpace: "nowrap" }}>{label}</th>
        )}</tr></thead>
        <tbody>{rows.map(({ script, stylePackLabel, country, architecture, statusLabel, score }) =>
          <tr key={script.id}>
            <td><strong>{script.title}</strong></td>
            <td><span className="wb-arch-badge">{stylePackLabel}</span></td>
            <td>{country}</td>
            <td>{architecture}</td>
            <td style={{ color: statusLabel === "质检通过" ? "var(--status-success)" : "var(--status-waiting)" }}>
              {statusLabel} · {score} 分
            </td>
            <td><time dateTime={script.updatedAt}>{script.updatedAt.includes("T")
              ? new Date(script.updatedAt).toLocaleString("zh-CN") : script.updatedAt}</time></td>
            <td><div className="wb-chips" style={{ whiteSpace: "nowrap" }}>
              <button className="wb-rewrite" onClick={() => onEdit(script)}>继续编辑 →</button>
              <button className="wb-rewrite" onClick={() => exportMarkdown(script)}>导出</button>
              {onDelete && <button className="wb-rewrite" onClick={() => {
                if (window.confirm(`确定删除《${script.title}》吗？`)) void onDelete(script);
              }}>删除</button>}
            </div></td>
          </tr>
        )}</tbody>
      </table>
      {!rows.length && <div className="wb-empty">
        <p>没有匹配的文稿</p>
        <button className="wb-chip" onClick={() => { setKeyword(""); setStylePackFilter(""); setArchitectureId(""); setStatus(""); }}>清空筛选</button>
      </div>}
    </div>
  </section>;
}
