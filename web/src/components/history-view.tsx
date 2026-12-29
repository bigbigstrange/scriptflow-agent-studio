"use client";

import { fetchMarkdown } from "@/lib/api-client";

import { Ellipsis, FileText, Download, Trash2, ArrowRight } from "lucide-react";
import { useMemo, useState } from "react";
import { ARCHITECTURES, COUNTRIES_AND_SCHOOLS, type HistoryScript } from "@/data/preview-data";
import type { StylePackMeta } from "@/lib/api-client";
import { analyzeScriptRedlines } from "@/lib/redline-checker";

interface HistoryViewProps {
  onDelete?: (script: HistoryScript) => void | Promise<void>;
  scripts: HistoryScript[];
  profiles: Record<string, string>;
  stylePacks?: StylePackMeta[];
  onNew: () => void;
  onEdit: (script: HistoryScript) => void;
  onNotify: (message: string) => void;
}

export function HistoryView({ scripts, profiles, stylePacks = [], onNew, onEdit, onNotify, onDelete }: HistoryViewProps) {
  const [company, setCompany] = useState(false);
  const shared = scripts.filter(script => script.ownerKey === ":company").length;
  const [keyword, setKeyword] = useState("");
  const [stylePackFilter, setStylePackFilter] = useState("");
  const [architectureId, setArchitectureId] = useState("");
  const [status, setStatus] = useState("");
  const [ip, setIp] = useState("");
  const [days, setDays] = useState("");
  const query = keyword.trim().toLowerCase();

  const allArchMap = new Map<string, string>(ARCHITECTURES.map(a => [a.id, a.name]));
  for (const pack of stylePacks) {
    for (const arch of pack.architectures) {
      allArchMap.set(arch.id, arch.name);
    }
  }
  const archFilterOptions = Array.from(allArchMap.entries());

  const records = useMemo(() => scripts.map(script => {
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
      script, body, score: script.canEdit === false ? script.criticScore : report.overallScore,
      statusLabel: (script.canEdit === false ? script.criticPassed : report.passed) ? "表达通过" : "待优化",
      stylePackId: packId,
      stylePackLabel,
      country: COUNTRIES_AND_SCHOOLS.find(c => c.id === script.country)?.name || script.country || "—",
      architecture: allArchMap.get(script.architectureId) || script.architectureId,
    };
  }).sort((a, b) => b.script.updatedAt.localeCompare(a.script.updatedAt)), [scripts, stylePacks]);
  const rows = records.filter(row =>
    (!company || row.script.ownerKey === ":company") &&
    (!ip || (row.script.ipProfileId || "unknown") === ip) &&
    (!days || Date.parse(row.script.updatedAt) >= Date.now() - Number(days) * 86400000) &&
    (!stylePackFilter || row.stylePackId === stylePackFilter) &&
    (!architectureId || row.script.architectureId === architectureId) &&
    (!status || row.statusLabel === status) &&
    [row.script.title, row.country, row.stylePackLabel, row.architecture, row.body].some(value => value.toLowerCase().includes(query))
  );

  async function exportMarkdown(script: HistoryScript) {
    let url: string;
    try {
      url = URL.createObjectURL(await fetchMarkdown(script.id));
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "导出失败");
      return;
    }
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
    {shared > 0 && <div className="ws-tabs" style={{ marginTop: 16 }}>
      <button aria-pressed={!company} onClick={() => setCompany(false)}>全部文稿</button>
      <button aria-pressed={company} onClick={() => setCompany(true)}>公司共享 {shared}</button>
    </div>}
    <div className="wb-filter studio-filters">
      <input type="search" aria-label="搜索文稿" placeholder="搜索文稿关键词" value={keyword}
        onChange={event => setKeyword(event.target.value)} />
      <select aria-label="创作 IP" value={ip} onChange={e => setIp(e.target.value)}>
        <option value="">全部 IP</option>
        {Object.entries(profiles).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        <option value="unknown">未记录 IP</option>
      </select>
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
        <option value="">全部状态</option><option>表达通过</option><option>待优化</option>
      </select>
      <select aria-label="更新时间" value={days} onChange={e => setDays(e.target.value)}>
        <option value="">全部时间</option><option value="7">近 7 天</option><option value="30">近 30 天</option>
      </select>
      <span role="status" style={{ marginLeft: "auto" }}>共 {rows.length} 篇</span>
    </div>
    <div className="studio-history" onKeyDown={event => {
      if (event.key !== "Escape") return;
      const menu = event.currentTarget.querySelector<HTMLDetailsElement>("details[open]");
      if (menu) { menu.open = false; menu.querySelector("summary")?.focus(); }
    }}>
      {rows.map(({ script, stylePackLabel, country, architecture, statusLabel, score }) =>
        <article key={script.id}>
          <button className="studio-open" onClick={() => onEdit(script)}>
            <span className="studio-file"><FileText size={20} /></span>
            <span className="studio-title"><strong>{script.title}</strong>
              <small>{[script.ownerKey === ":company" && "公司共享", profiles[script.ipProfileId || ""], stylePackLabel, country === "—" ? "" : country, architecture.split(/[（(｜·]/)[0]].filter(Boolean).join(" · ")}</small>
            </span>
            <small data-passed={statusLabel === "表达通过"}>{statusLabel} · {score} 分</small>
            <time dateTime={script.updatedAt}>{script.updatedAt.includes("T") ? new Date(script.updatedAt).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" }) : script.updatedAt}</time>
            <span className="studio-continue">{script.canEdit === false ? "只读查看" : "继续编辑"} <ArrowRight size={15} /></span>
          </button>
          {script.canEdit === false || script.canExport === false ? <span /> : <details className="studio-more" name="history-menu" onBlur={e => {
            if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false;
          }}>
            <summary aria-label={"更多操作 · " + script.title}><Ellipsis size={18} /></summary>
            <div onClick={e => { e.currentTarget.parentElement?.removeAttribute("open"); }}>
              <button onClick={() => exportMarkdown(script)}><Download size={15} />导出 Markdown</button>
              {onDelete && <button onClick={() => {
                if (window.confirm("确定永久删除《" + script.title + "》？删除后无法恢复。")) void onDelete(script);
              }}><Trash2 size={15} />删除文稿</button>}
            </div>
          </details>}
        </article>
      )}
      {!rows.length && <div className="wb-empty">
        <p>没有匹配的文稿</p>
        <button className="wb-chip" onClick={() => { setKeyword(""); setStylePackFilter(""); setArchitectureId(""); setStatus(""); setDays(""); setIp(""); }}>清空筛选</button>
      </div>}
    </div>
  </section>;
}
