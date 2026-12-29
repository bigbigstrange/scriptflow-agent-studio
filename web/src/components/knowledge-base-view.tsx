"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ARCHITECTURES, COUNTRIES_AND_SCHOOLS, SAMPLE_BAD_DRAFT,
  type Architecture,
} from "@/data/preview-data";
import { FileSpreadsheet, FileText, Search, RefreshCw, Upload, Download } from "lucide-react";
import { FileApproval, labels, expired } from "./materials-view";
import { submitKbFile, downloadKbFile, triggerBlobDownload } from "@/lib/api-client";
import { analyzeScriptRedlines } from "@/lib/redline-checker";
import { fetchKbDocument, syncKb, uploadKbFile, type KBCategorySummary, type KBDocumentPreview,
  type KBFileItem, type KBOverview } from "@/lib/api-client";
import { ArchitectureDrawer } from "./create-studio";
import "@/styles/workbench.css";

interface KnowledgeBaseViewProps {
  accountId: string;
  onChanged: () => void;
  initialCategoryId?: string | null;
  initialFile?: string;
  apiConnected?: boolean;
  kbOverview?: KBOverview | null;
  onKbOverviewChange?: (overview: KBOverview) => void;
  onNotify?: (message: string) => void;
}

const methodId = "methodology";
const sampleChecks = analyzeScriptRedlines(SAMPLE_BAD_DRAFT).items;

function KnowledgeDialog({ title, drawer, onClose, children }: {
  title: string; drawer?: boolean; onClose: () => void; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog className={"wb-dialog " + (drawer ? "wb-drawer" : "wb-import-dialog")} ref={ref} aria-label={title}
    style={drawer ? { margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", borderRadius: 0, animationName: "wb-slide-in" } : undefined}
    onCancel={onClose}
    onClick={event => {
      if (event.target !== event.currentTarget) return;
      const rect = event.currentTarget.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) onClose();
    }}>
    <header className="wb-recent-head"><h2 style={{ overflowWrap: "anywhere" }}>{title}</h2>
      <button className="wb-icon-btn" aria-label="关闭" onClick={onClose}>×</button></header>
    {children}
  </dialog>;
}

function ImportDialog({ overview, active, onClose, onChange, onNotify }: {
  overview: KBOverview | null; active: string; onClose: () => void;
  onChange: (overview: KBOverview) => void; onNotify?: (message: string) => void;
}) {
  const [target, setTarget] = useState(overview?.categories.find(c => c.id === active)?.id ?? overview?.categories[0]?.id ?? "");
  const [subfolder, setSubfolder] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState<"sync" | "upload" | null>(null);
  const [message, setMessage] = useState("");
  const category = overview?.categories.find(c => c.id === target);

  async function submit(action: "sync" | "upload") {
    if (busy || !overview || (action === "upload" && (!file || !category))) return;
    setBusy(action);
    setMessage("");
    try {
      const updated = action === "sync" ? await syncKb() : (await uploadKbFile(target, subfolder.trim(), file!)).overview;
      onChange(updated);
      const status = (action === "sync" ? "已同步 " : "上传成功，知识库共 ") + updated.total_files + " 份文档";
      onNotify?.(status);
      setMessage(status);
      if (action === "upload") onClose();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "操作失败，请重试");
    } finally {
      setBusy(null);
    }
  }
  return <KnowledgeDialog title="导入与更新资料" onClose={onClose}>
    {overview ? <div style={{ display: "grid", gap: 16 }}>
      <button className="wb-chip" style={{ justifySelf: "start" }} disabled={!!busy} onClick={() => submit("sync")}>{busy === "sync" ? "刷新中…" : "刷新列表"}</button>
      <form className="wb-panel" style={{ display: "grid", gap: 12 }} onSubmit={event => { event.preventDefault(); void submit("upload"); }}>
        <label>分类<select className="wb-field" value={target} onChange={event => { setTarget(event.target.value); setSubfolder(""); }}>
          {overview.categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label>子目录（选填）<input className="wb-field" list="kb-upload-folders" placeholder="选择或输入子目录"
          value={subfolder} onChange={event => setSubfolder(event.target.value)} /></label>
        <datalist id="kb-upload-folders">{category?.subfolders.map(name => <option key={name} value={name} />)}</datalist>
        <label>文件<input className="wb-field" type="file" accept=".docx,.md,.txt,.pdf,.xlsx,.csv,.json"
          onChange={event => setFile(event.target.files?.[0] ?? null)} /></label>
        <button className="wb-primary" type="submit" disabled={!!busy || !file || !category}>{busy === "upload" ? "上传中…" : "导入资料"}</button>
      </form>
      {message && <p role="status">{message}</p>}
    </div> : <p role="status">知识库尚未连接，连接后可导入资料。</p>}
  </KnowledgeDialog>;
}

function statusOf(file: KBFileItem) {
  return !file.approval ? "未送审" : expired(file.approval) ? "已过期" : labels[file.approval.status];
}

function DocumentDrawer({ file, onClose, onReview, changed }: {
  file: KBFileItem; onClose: () => void; onReview: (id: string) => void; changed: () => void;
}) {
  const [preview, setPreview] = useState<KBDocumentPreview>();
  const [unreadable, setUnreadable] = useState(!file.readable);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!file.readable) return;
    let active = true;
    fetchKbDocument(file.category_id, file.relative_path).then(result => {
      if (active) setPreview(result);
    }).catch(reason => {
      if (active) { setUnreadable(true); setError(reason instanceof Error ? reason.message : "读取正文失败"); }
    });
    return () => { active = false; };
  }, [file.category_id, file.relative_path, file.readable]);
  const resubmit = file.approval?.status === "rejected";
  const manual = unreadable || preview?.truncated;
  async function run(action: "submit" | "download") {
    if (busy) return;
    setBusy(true); setError("");
    try {
      if (action === "download") triggerBlobDownload(await downloadKbFile(file), file.name);
      else {
        const item = await submitKbFile(file, text.trim());
        changed(); onReview(item.id);
      }
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }
  return <KnowledgeDialog title={file.name} drawer onClose={() => { if (!busy) onClose(); }}>
    <div className="library-tools">
      <button className="wb-chip" disabled={busy} onClick={() => void run("download")}><Download size={14} />下载原件</button>
      {file.approval && !resubmit ? <button className="wb-primary" onClick={() => onReview(file.approval!.id)}>
        {file.approval.status === "pending" ? "审批资料" : "查看审批"}</button> :
        <button className="wb-primary" disabled={busy || (manual ? !text.trim() : !preview?.excerpt.trim())}
          onClick={() => void run("submit")}>{resubmit ? "重新送审" : "提交审批"}</button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {(!file.approval || resubmit) && manual && <label className="ws-field">
      {unreadable ? "待审摘录（请下载核对原件）" : "待审摘录（从原文复制连续片段，最多 32000 字）"}
      <textarea rows={5} maxLength={32000} value={text} onChange={e => setText(e.target.value)} />
    </label>}
    {preview ? <>{preview.truncated && <small>预览前 32000 字 · 全文 {preview.char_count} 字</small>}
      <article className="ws-text">{preview.excerpt || "正文为空"}</article>
    </> : <p role="status">{unreadable ? "此格式请下载查看" : "正在读取正文…"}</p>}
  </KnowledgeDialog>;
}

function LocalFiles({ category, initialFile, accountId, onChanged, onNotify }: {
  category: KBCategorySummary; initialFile?: string;
} & Pick<KnowledgeBaseViewProps, "accountId" | "onChanged" | "onNotify">) {
  const selected = category.files.find(file => file.relative_path === initialFile);
  const [folder, setFolder] = useState(selected?.subfolder ?? "");
  const [search, setSearch] = useState(selected?.name ?? "");
  const [status, setStatus] = useState("");
  const [limit, setLimit] = useState(30);
  const [preview, setPreview] = useState<KBFileItem | null>(selected ?? null);
  const [review, setReview] = useState("");
  const query = search.trim().toLowerCase();
  const files = category.files.filter(file => (!folder || file.subfolder === folder || file.subfolder.startsWith(folder + "/"))
    && (!status || statusOf(file) === status) && file.name.toLowerCase().includes(query));
  const openReview = (id: string) => { setPreview(null); setReview(id); };
  return <section className="library-files">
    <div className="library-filters">
      <label><Search size={16} /><input type="search" aria-label="搜索文件名" placeholder="搜索文件名" value={search}
        onChange={e => { setSearch(e.target.value); setLimit(30); }} /></label>
      <select aria-label="子目录筛选" value={folder} onChange={e => { setFolder(e.target.value); setLimit(30); }}>
        <option value="">全部子目录</option>
        {category.subfolders.map(name => <option key={name} value={name}>{name}</option>)}
      </select>
      <select aria-label="审批状态" value={status} onChange={e => { setStatus(e.target.value); setLimit(30); }}>
        <option value="">全部状态</option>
        {["未送审", ...Object.values(labels), "已过期"].map(value => <option key={value}>{value}</option>)}
      </select>
    </div>
    <div className="ws-list" aria-label="文件列表">
      {files.slice(0, limit).map(file => {
        const state = statusOf(file);
        const Icon = file.extension === ".xlsx" ? FileSpreadsheet : FileText;
        return <div key={file.file_id} className="library-row">
          <button type="button" className="library-name" onClick={() => setPreview(file)} title={file.name}>
            <Icon size={19} /><span className="ws-title"><strong>{file.name}</strong>
            <small>{file.subfolder && file.subfolder + " · "}{new Date(file.updated_at).toLocaleDateString("zh-CN")}</small></span>
          </button>
          <span className="ws-tag" data-tone={state === "已授权" ? "ok" : state === "待审批" ? "wait" : ""}>{state}</span>
          <button className="wb-chip" aria-label={(state === "已退回" ? "重新送审" : file.approval ? "查看审批" : "预览并送审") + " · " + file.name}
            onClick={() => file.approval && state !== "已退回" ? openReview(file.approval.id) : setPreview(file)}>
            {file.approval ? state === "已退回" ? "重新送审" : state === "待审批" ? "审批" : "管理授权" : "预览送审"}
          </button>
        </div>;
      })}
      {!files.length && <p className="wb-empty">{category.file_count ? "没有匹配的文件" : "此分类暂无文件"}</p>}
    </div>
    {files.length > limit && <button className="wb-chip" onClick={() => setLimit(limit + 30)}>显示更多 · 剩余 {files.length - limit} 份</button>}
    {preview && <DocumentDrawer key={preview.file_id} file={preview} changed={onChanged}
      onClose={() => setPreview(null)} onReview={id => {
        if (!preview.approval || preview.approval.status === "rejected") onNotify?.("已提交审批");
        openReview(id);
      }} />}
    {review && <FileApproval id={review} accountId={accountId} close={() => setReview("")}
      done={message => { setReview(""); onChanged(); onNotify?.(message); }} />}
  </section>;
}

function MethodLibrary() {
  const [example, setExample] = useState<Architecture | null>(null);
  return <section><h2>主干架构与示例文章</h2>
    <div className="wb-architectures">{ARCHITECTURES.map(item => <article key={item.id} className="wb-architecture-card">
      <h3>{item.name}</h3><p>{item.tagline}</p><button className="wb-rewrite" onClick={() => setExample(item)}>查看示例文章</button>
    </article>)}</div>
    <div className="wb-checker"><section className="wb-panel"><h2>院校官网优先核验</h2>
      <p>先查目标入学年份的院校项目页，核对适用对象与截止日期。遇到旧稿与现行要求冲突，保留来源和差异，以官网为准。</p>
      {COUNTRIES_AND_SCHOOLS.map(country => <details key={country.id} className="wb-check-item"><summary>{country.name} · {country.schools.length} 所院校</summary>
        <ul>{country.schools.map(school => <li key={school.id}>{school.name} · {school.official_domains.map((domain, i) =>
          <span key={domain}>{i > 0 && " / "}<a href={"https://" + domain + "/"} target="_blank" rel="noreferrer">{domain}</a></span>)}</li>)}</ul>
      </details>)}
    </section><section className="wb-panel"><h2>小红书红线词典</h2>
      <div className="wb-check-item"><h3>录取承诺</h3><p>保录、100%、百分百、内部名额、稳进</p></div>
      <div className="wb-check-item"><h3>服务承诺与引流</h3><p>全包、全程带、加我微信、私聊微信</p></div>
      <div className="wb-check-item"><h3>样稿对照</h3><blockquote>{SAMPLE_BAD_DRAFT}</blockquote>
        {sampleChecks.filter(item => item.status === "veto").map(item => <p key={item.id}><strong>{item.name}</strong> · {item.matches.join("、")}</p>)}</div>
    </section></div>
    {example && <ArchitectureDrawer architecture={example} onClose={() => setExample(null)} />}
  </section>;
}

export function KnowledgeBaseView(props: KnowledgeBaseViewProps) {
  return <KnowledgeTabs key={props.initialCategoryId} {...props} />;
}

function KnowledgeTabs({ accountId, onChanged, initialCategoryId, initialFile, apiConnected, kbOverview, onKbOverviewChange, onNotify }: KnowledgeBaseViewProps) {
  const [localOverview, setLocalOverview] = useState(kbOverview);
  const overview = apiConnected ? kbOverview ?? localOverview : null;
  const tabs = [
    ...(overview?.categories.map(c => ({ id: c.id, label: c.name + " · " + c.file_count })) ?? []),
    { id: methodId, label: "方法论与示例" },
  ];
  const [chosen, setActive] = useState(initialCategoryId);
  const active = tabs.find(t => t.id === chosen)?.id ?? tabs[0].id;
  const [importOpen, setImportOpen] = useState(false);
  const local = overview?.categories.find(c => c.id === active);
  if (!overview) return <section className="ws-page"><p className="wb-empty" role="status">正在连接团队文件库…</p>
    <button className="wb-chip" onClick={onChanged}>重新加载</button></section>;
  return <section className="ws-page library-page">
    <header>
      <h1>文件库 <small>{overview.total_files} 份</small></h1>
      <div className="ws-actions">
        <button className="wb-icon-btn" aria-label="刷新文件库" onClick={onChanged}><RefreshCw size={16} /></button>
        <button className="wb-primary" onClick={() => setImportOpen(true)}><Upload size={15} />导入文件</button>
      </div>
    </header>
    <div className="wb-categories" role="tablist" aria-label="知识库目录">{tabs.map(tab =>
      <button key={tab.id} role="tab" aria-selected={tab.id === active} onClick={() => setActive(tab.id)}>{tab.label}</button>)}</div>
    <div role="tabpanel" aria-label={tabs.find(tab => tab.id === active)?.label}>
      {local ? <LocalFiles accountId={accountId} onChanged={onChanged} onNotify={onNotify} category={local} key={local.id} initialFile={active === initialCategoryId ? initialFile : undefined} /> :
        <MethodLibrary />}
    </div>
    {importOpen && <ImportDialog overview={overview ?? null} active={active} onNotify={onNotify} onClose={() => setImportOpen(false)}
      onChange={updated => { setLocalOverview(updated); onKbOverviewChange?.(updated); }} />}
  </section>;
}
