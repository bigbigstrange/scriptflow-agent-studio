"use client";

import { useEffect, useRef, useState } from "react";
import {
  ARCHITECTURES, COUNTRIES_AND_SCHOOLS, KNOWLEDGE_BASE_CATEGORIES, SAMPLE_BAD_DRAFT,
  type Architecture, type KnowledgeCategory,
} from "@/data/preview-data";
import { analyzeScriptRedlines } from "@/lib/redline-checker";
import { ArchitectureDrawer } from "./create-studio";
import "@/styles/workbench.css";

interface KnowledgeBaseViewProps {
  initialCategoryId?: string | null;
  onNotify?: (message: string) => void;
}

const methodId = "methodology";
const rootFolder = "运营留学xiaolin资料/知识库内容";
const sampleChecks = analyzeScriptRedlines(SAMPLE_BAD_DRAFT).items;

function ImportPreview({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog className="wb-dialog wb-import-dialog" ref={ref} aria-label="同步/导入资料（预览）" onCancel={onClose}
    onClick={event => {
      if (event.target !== event.currentTarget) return;
      const rect = event.currentTarget.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) onClose();
    }}>
    <h2>同步/导入资料（预览）</h2>
    <p>下一阶段接通后端后，可一键索引以下本地目录中的文件，并按子目录同步到知识库。</p>
    <p className="wb-verification">{rootFolder}</p>
    <button className="wb-primary" onClick={onClose}>知道了</button>
  </dialog>;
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

function KnowledgeTabs({ initialCategoryId, onNotify }: KnowledgeBaseViewProps) {
  const tabs = [
    ...KNOWLEDGE_BASE_CATEGORIES.map(c => ({
      id: c.id, label: c.name + " (" + (c.status === "ready_for_sync" ? c.fileCount : "待导入") + ")",
    })),
    { id: methodId, label: "方法论与示例库" },
  ];
  const [active, setActive] = useState(tabs.find(tab => tab.id === initialCategoryId)?.id || tabs[0].id);
  const [importOpen, setImportOpen] = useState(false);
  const category = KNOWLEDGE_BASE_CATEGORIES.find(c => c.id === active);
  return <section className="wb-content">
    <header className="wb-chips" style={{ justifyContent: "space-between", marginBottom: 20 }}>
      <div><h1>留学知识库</h1><p>本地目录规划 · {rootFolder}</p></div>
      <button className="wb-primary" onClick={() => setImportOpen(true)}>同步/导入资料（预览）</button>
    </header>
    <div className="wb-categories" role="tablist" aria-label="知识库目录">{tabs.map(tab =>
      <button key={tab.id} role="tab" aria-selected={tab.id === active} onClick={() => setActive(tab.id)}>{tab.label}</button>)}</div>
    <div role="tabpanel" aria-label={tabs.find(tab => tab.id === active)?.label}>
      {category ? <CategoryFiles category={category} key={category.id} /> : <MethodLibrary />}
    </div>
    {importOpen && <ImportPreview onClose={() => { setImportOpen(false); onNotify?.("本地目录待接入"); }} />}
  </section>;
}
