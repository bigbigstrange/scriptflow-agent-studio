"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ARCHITECTURES, COUNTRIES_AND_SCHOOLS, KNOWLEDGE_BASE_CATEGORIES, SAMPLE_BAD_DRAFT,
  type Architecture, type KnowledgeCategory,
} from "@/data/preview-data";
import { analyzeScriptRedlines } from "@/lib/redline-checker";
import { fetchKbDocument, syncKb, uploadKbFile, type KBCategorySummary, type KBDocumentPreview,
  type KBFileItem, type KBOverview } from "@/lib/api-client";
import { ArchitectureDrawer } from "./create-studio";
import "@/styles/workbench.css";

interface KnowledgeBaseViewProps {
  initialCategoryId?: string | null;
  initialFile?: string;
  apiConnected?: boolean;
  kbOverview?: KBOverview | null;
  onKbOverviewChange?: (overview: KBOverview) => void;
  onNotify?: (message: string) => void;
}

const methodId = "methodology";
const rootFolder = "运营留学xiaolin资料/知识库内容";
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
  return <KnowledgeDialog title="同步/导入资料" onClose={onClose}>
    {overview ? <div style={{ display: "grid", gap: 16 }}>
      <section className="wb-panel"><h3>重新扫描本地文件夹</h3><p style={{ overflowWrap: "anywhere" }}>{overview.root_dir}</p>
        <button className="wb-chip" disabled={!!busy} onClick={() => submit("sync")}>{busy === "sync" ? "扫描中…" : "重新扫描"}</button></section>
      <form className="wb-panel" style={{ display: "grid", gap: 12 }} onSubmit={event => { event.preventDefault(); void submit("upload"); }}>
        <h3>上传新资料到知识库</h3>
        <label>目标分类<select className="wb-field" value={target} onChange={event => { setTarget(event.target.value); setSubfolder(""); }}>
          {overview.categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label>子目录<input className="wb-field" list="kb-upload-folders" placeholder="选择或输入子目录，留空存入根目录"
          value={subfolder} onChange={event => setSubfolder(event.target.value)} /></label>
        <datalist id="kb-upload-folders">{category?.subfolders.map(name => <option key={name} value={name} />)}</datalist>
        <label>本地文件<input className="wb-field" type="file" accept=".docx,.md,.txt,.pdf,.xlsx,.csv,.json"
          onChange={event => setFile(event.target.files?.[0] ?? null)} /></label>
        <button className="wb-primary" type="submit" disabled={!!busy || !file || !category}>{busy === "upload" ? "上传中…" : "上传并入库"}</button>
      </form>
      {message && <p role="status">{message}</p>}
    </div> : <p className="wb-verification">当前为静态预览。连接本地引擎后可重新扫描或上传资料。</p>}
  </KnowledgeDialog>;
}

function DocumentDrawer({ file, notice, onClose }: { file: KBFileItem; notice: string; onClose: () => void }) {
  const [preview, setPreview] = useState<KBDocumentPreview | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    fetchKbDocument(file.category_id, file.relative_path).then(result => {
      if (active) setPreview(result);
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : "读取正文失败");
    });
    return () => { active = false; };
  }, [file.category_id, file.relative_path]);
  return <KnowledgeDialog title={file.name} drawer onClose={onClose}>
    <p className="wb-verification">{preview?.isolation_notice ?? notice}</p>
    {preview ? <><p>全文 {preview.char_count} 字 · {preview.truncated ? "预览已截断" : "完整正文"}</p>
      <div style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", lineHeight: 1.8 }}>{preview.excerpt || "正文为空"}</div>
    </> : <p role="status">{error || "正在读取正文…"}</p>}
  </KnowledgeDialog>;
}

function LocalFiles({ category, initialFile }: { category: KBCategorySummary; initialFile?: string }) {
  const selected = category.files.find(file => file.relative_path === initialFile);
  const [folder, setFolder] = useState(selected?.subfolder ?? "");
  const [search, setSearch] = useState(selected?.name ?? "");
  const [limit, setLimit] = useState(30);
  const [preview, setPreview] = useState<KBFileItem | null>(selected?.readable ? selected : null);
  const query = search.trim().toLowerCase();
  const files = category.files.filter(file => (!folder || file.subfolder === folder || file.subfolder.startsWith(folder + "/")) && file.name.toLowerCase().includes(query));
  function selectFolder(value: string) { setFolder(value); setLimit(30); }
  return <section><p className="wb-verification">{category.isolation_notice}</p>
    <div className="wb-subfolders" role="group" aria-label="子目录筛选">
      <button aria-pressed={!folder} onClick={() => selectFolder("")}>全部子目录</button>
      {category.subfolders.map(name => <button key={name} aria-pressed={folder === name} onClick={() => selectFolder(name)}>{name}</button>)}
    </div>
    <div className="wb-filter"><input type="search" aria-label="搜索文件名" placeholder="搜索文件名" value={search}
      onChange={event => { setSearch(event.target.value); setLimit(30); }} /></div>
    <div className="wb-table-wrap"><table className="wb-table"><caption style={{ textAlign: "left", padding: "12px 16px" }}>文档 · {files.length} 条</caption>
      <thead><tr>{["文件名", "子目录", "大小", "更新时间", "操作"].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{files.slice(0, limit).map(file => <tr key={file.file_id}><td>{file.name}</td><td>{file.subfolder || "根目录"}</td>
        <td>{file.size_bytes.toLocaleString()} B</td><td>{new Date(file.updated_at).toLocaleString("zh-CN")}</td>
        <td><button className="wb-rewrite" disabled={!file.readable} onClick={() => setPreview(file)}>预览正文</button></td></tr>)}</tbody>
    </table>{!files.length && <p className="wb-empty">{category.file_count ? "没有匹配的文档" : "等待导入资料"}</p>}</div>
    {files.length > limit && <button className="wb-chip" onClick={() => setLimit(limit + 30)}>显示更多</button>}
    {preview && <DocumentDrawer key={preview.file_id} file={preview} notice={category.isolation_notice} onClose={() => setPreview(null)} />}
  </section>;
}

function CategoryFiles({ category }: { category: KnowledgeCategory }) {
  const [folder, setFolder] = useState("");
  const [search, setSearch] = useState("");
  const query = search.trim().toLowerCase();
  const ready = category.status === "ready_for_sync";
  const files = category.files.map(path => {
    const slash = path.lastIndexOf("/");
    return { path, folderName: path.slice(0, slash), filename: path.slice(slash + 1) };
  }).filter(file => (!folder || folder === file.folderName) && file.filename.toLowerCase().includes(query));

  return <section>
    <div className="wb-subfolders" role="group" aria-label="子目录筛选">
      <button aria-pressed={!folder} onClick={() => setFolder("")}>全部子目录</button>
      {category.subfolders.map(name => <button key={name} aria-pressed={folder === name} onClick={() => setFolder(name)}>{name}</button>)}
    </div>
    <div className="wb-filter"><input type="search" aria-label="搜索文件名" placeholder="搜索文件名" value={search} onChange={event => setSearch(event.target.value)} /></div>
    {ready ? <>
      <p className="wb-verification">仅提取客观事实与政策，不照搬旧稿写法</p>
      <div className="wb-table-wrap"><table className="wb-table"><caption style={{ textAlign: "left", padding: "12px 16px" }}>代表文档 · {files.length} 条</caption>
        <thead><tr><th scope="col">文件名</th><th scope="col">子目录</th></tr></thead>
        <tbody>{files.map(file => <tr key={file.path}><td>{file.filename}</td><td>{file.folderName}</td></tr>)}</tbody>
      </table>{files.length === 0 && <p className="wb-empty">没有匹配的文档</p>}</div>
    </> : <>
      <div className="wb-openings">{category.subfolders.filter(name => !folder || name === folder).map(name =>
        <div className="wb-panel" key={name}><strong>{name}</strong></div>)}</div>
      <div className="wb-panel wb-empty"><h3>{query ? "没有匹配的文档" : "等待导入资料"}</h3>
        <p>本地目录 · {rootFolder}/{category.name}{folder && "/" + folder}</p>
        <p>将资料放入对应子目录，接通索引后即可按文件名查找。</p></div>
    </>}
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

function KnowledgeTabs({ initialCategoryId, initialFile, apiConnected, kbOverview, onKbOverviewChange, onNotify }: KnowledgeBaseViewProps) {
  const [localOverview, setLocalOverview] = useState(kbOverview);
  const overview = apiConnected ? kbOverview ?? localOverview : null;
  const tabs = [
    ...(overview ? overview.categories.map(c => ({ id: c.id, label: c.name + " (" + c.file_count + ")" })) : KNOWLEDGE_BASE_CATEGORIES.map(c => ({
      id: c.id, label: c.name + " (" + (c.status === "ready_for_sync" ? c.fileCount : "待导入") + ")",
    }))),
    { id: methodId, label: "方法论与示例库" },
  ];
  const [active, setActive] = useState(tabs.find(tab => tab.id === initialCategoryId)?.id || tabs[0].id);
  const [importOpen, setImportOpen] = useState(false);
  const category = KNOWLEDGE_BASE_CATEGORIES.find(c => c.id === active);
  const local = overview?.categories.find(c => c.id === active);
  return <section className="wb-content">
    <header className="wb-chips" style={{ justifyContent: "space-between", marginBottom: 20 }}>
      <div style={{ minWidth: 0 }}><h1>留学知识库</h1><p style={{ overflowWrap: "anywhere" }}>{overview ?
        overview.root_dir + " · 已同步 " + overview.total_files + " 份文档" : "本地目录规划 · " + rootFolder}</p></div>
      <button className="wb-primary" onClick={() => setImportOpen(true)}>同步/导入资料{!overview && "（预览）"}</button>
    </header>
    <div className="wb-categories" role="tablist" aria-label="知识库目录">{tabs.map(tab =>
      <button key={tab.id} role="tab" aria-selected={tab.id === active} onClick={() => setActive(tab.id)}>{tab.label}</button>)}</div>
    <div role="tabpanel" aria-label={tabs.find(tab => tab.id === active)?.label}>
      {local ? <LocalFiles category={local} key={local.id} initialFile={active === initialCategoryId ? initialFile : undefined} /> :
        category ? <CategoryFiles category={category} key={category.id} /> : <MethodLibrary />}
    </div>
    {importOpen && <ImportDialog overview={overview ?? null} active={active} onNotify={onNotify} onClose={() => setImportOpen(false)}
      onChange={updated => { setLocalOverview(updated); onKbOverviewChange?.(updated); }} />}
  </section>;
}
