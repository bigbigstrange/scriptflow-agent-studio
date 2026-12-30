"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  Activity, ArrowRight, BookOpen, ListChecks, FolderCheck, ChevronDown, ChevronRight, FileClock, FileText,
  AudioLines, Menu, PanelLeftClose, PanelLeftOpen, PenLine, Plus,
  Search, Settings, SlidersHorizontal, Sparkles, Users, X,
} from "lucide-react";
import {
  ARCHITECTURES, INITIAL_HISTORY_SCRIPTS, type HistoryScript,
} from "@/data/preview-data";
import "@/styles/workbench.css";
import { searchKb, type ApiMode, type KBCategorySummary, type KBSearchHit } from "@/lib/api-client";

export type NavPageId = "materials" | "jobs" | "create" | "knowledge" | "history" | "disassembly" | "audit" | "members" | "rules";

export type WorkbenchDestination =
  | { kind: "new" | "home" }
  | { kind: "script" | "architecture"; id: string }
  | { kind: "category"; id: string; file?: string };

export interface WorkbenchShellProps {
  pendingCount?: number;
  onOpenAccountSwitch?: () => void;
  onSwitchToMember?: () => void | Promise<void>;
  onOpenMyRules?: () => void;
  isAdmin?: boolean;
  operatorName?: string;
  clientIp?: string;
  onChangeOperatorName?: (name: string) => void;
  kbCategories?: KBCategorySummary[];
  apiConnected?: boolean;
  hasGeminiKey?: boolean;
  apiMode?: ApiMode;
  activeModel?: string;
  schoolsCount?: number;
  onChangeApiMode?: (mode: ApiMode) => void;
  page: NavPageId;
  children: ReactNode;
  onNavigate: (page: NavPageId, destination?: WorkbenchDestination) => void;
  history?: HistoryScript[];
  isHomeAtmosphere?: boolean;
}

const memberPages = [
  { id: "create", name: "写稿工作台", icon: PenLine },
  { id: "jobs", name: "生成任务", icon: ListChecks },
  { id: "history", name: "历史文稿", icon: FileClock },
  { id: "disassembly", name: "风格与拆解", icon: Sparkles },
  { id: "materials", name: "资料与审批", icon: FolderCheck },
] as const;

const managementPages = [
  { id: "rules", name: "写稿规则", icon: SlidersHorizontal },
  { id: "audit", name: "记录与用量", icon: Activity },
  { id: "members", name: "团队成员", icon: Users },
] as const;

const studioPages = [...memberPages, { id: "knowledge", name: "企业知识库", icon: BookOpen }] as const;
const adminPages = [...studioPages, ...managementPages] as const;

interface SearchEntry {
  label: string;
  group: string;
  page: NavPageId;
  destination: WorkbenchDestination;
}

function SearchModal({ history, kbCategories, isAdmin, onNavigate, onClose }: {
  history: HistoryScript[];
  kbCategories?: KBCategorySummary[];
  isAdmin: boolean;
  onNavigate: WorkbenchShellProps["onNavigate"];
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const term = query.trim();
  const [remote, setRemote] = useState<{ query: string; hits: KBSearchHit[] } | null>(null);
  useEffect(() => {
    if (!isAdmin || !kbCategories || !term) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const response = await searchKb(term);
        if (active) setRemote(response);
      } catch {
        if (active) setRemote(null);
      }
    }, 300);
    return () => { active = false; window.clearTimeout(timer); };
  }, [isAdmin, kbCategories, term]);
  useEffect(() => {
    const node = dialog.current;
    node?.showModal();
    return () => node?.close();
  }, []);
  const categories = isAdmin ? (kbCategories ?? []) : [];
  const documents: SearchEntry[] = [];
  if (isAdmin) {
    for (const category of categories) {
      for (const file of category.files) {
        if (kbCategories && documents.length >= 120) break;
        const path = file.relative_path;
        documents.push({ label: path, group: category.name, page: "knowledge",
          destination: { kind: "category", id: category.id, file: path } });
      }
    }
  }
  const entries: SearchEntry[] = [
    ...history.map((script): SearchEntry => ({
      label: script.title, group: "历史文稿", page: "history", destination: { kind: "script", id: script.id },
    })),
    ...(isAdmin ? categories.map((category): SearchEntry => ({
      label: category.name, group: "知识库", page: "knowledge", destination: { kind: "category", id: category.id },
    })) : []),
    ...documents,
    ...ARCHITECTURES.map((arch): SearchEntry => ({
      label: arch.name, group: "架构", page: "create", destination: { kind: "architecture", id: arch.id },
    })),
  ];
  const results = entries.filter(entry => (entry.label + " " + entry.group).toLowerCase().includes(term.toLowerCase()));
  if (isAdmin && kbCategories && remote?.query === term) {
    const displayed = new Set(results.flatMap(({ destination }) => destination.kind === "category" && destination.file
      ? [destination.id + "/" + destination.file] : []));
    for (const hit of remote.hits) {
      if (!displayed.has(hit.category_id + "/" + hit.relative_path)) {
        results.push({ label: hit.relative_path, group: hit.category_name, page: "knowledge",
          destination: { kind: "category", id: hit.category_id, file: hit.relative_path } });
      }
    }
  }
  function select(entry: SearchEntry) {
    onClose();
    onNavigate(entry.page, entry.destination);
  }
  return (
    <dialog ref={dialog} className="wb-dialog wb-search-dialog" aria-label="工作台搜索"
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="wb-search-field">
        <Search size={19} aria-hidden="true" />
        <input autoFocus aria-label={isAdmin ? "搜索文稿、知识库与架构" : "搜索历史文稿与架构"}
          placeholder={isAdmin ? "搜索文稿、知识库与架构" : "搜索历史文稿与架构"}
          value={query} onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing && results[0]) select(results[0]);
            if (event.key === "ArrowDown") {
              event.preventDefault();
              dialog.current?.querySelector<HTMLButtonElement>(".wb-result")?.focus();
            }
          }} />
        <button className="wb-icon-btn" aria-label="关闭搜索" onClick={onClose}><X size={18} /></button>
      </div>
      <div className="wb-results">
        {results.map(entry => (
          <button key={entry.group + "/" + entry.label + "/" + entry.destination.kind + "/" + ("id" in entry.destination ? entry.destination.id : "")}
            className="wb-result" onClick={() => select(entry)}>
            <span>{entry.destination.kind === "category" && entry.destination.file ? entry.label.split(/[\\/]/).pop() : entry.label}</span><small>{entry.group}</small>
          </button>
        ))}
        {!results.length && <div className="wb-empty" role="status">未找到匹配结果</div>}
      </div>
    </dialog>
  );
}

export function WorkbenchShell({ pendingCount = 0, page, onNavigate, history = INITIAL_HISTORY_SCRIPTS, children, isHomeAtmosphere,
  apiConnected, hasGeminiKey, apiMode = "auto", onChangeApiMode, kbCategories,
  isAdmin = false, operatorName = "", clientIp, onChangeOperatorName, onOpenAccountSwitch, onSwitchToMember, onOpenMyRules }: WorkbenchShellProps) {
  const pages = isAdmin === true ? adminPages : memberPages;
  const displayName = operatorName || (isAdmin ? "管理员" : "运营同事");
  const live = apiMode === "live" || (apiMode === "auto" && hasGeminiKey);
  const engineLabel = apiConnected ? (live ? "AI 写作模式" : "演示模式") : "本地模式";
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const positions = useRef(new Map<NavPageId, number>());
  useLayoutEffect(() => {
    const main = mainRef.current;
    if (!main) return;
    main.scrollTop = positions.current.get(page) ?? 0;
    function remember() { if (main) positions.current.set(page, main.scrollTop); }
    main.addEventListener("scroll", remember);
    return () => main.removeEventListener("scroll", remember);
  }, [page]);
  const [search, setSearch] = useState(false);
  const [account, setAccount] = useState(false);
  const [recentFilter, setRecentFilter] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const closeDrawer = useRef<HTMLButtonElement>(null);
  const sidebar = useRef<HTMLElement>(null);
  const accountWrap = useRef<HTMLDivElement>(null);
  const accountButton = useRef<HTMLButtonElement>(null);
  const settingsButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (document.querySelector("dialog[open]")) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setAccount(false);
        setDrawer(false);
        setSearch(true);
      }
      if (event.key === "Escape") {
        if (drawer) requestAnimationFrame(() => trigger.current?.focus());
        if (account) accountButton.current?.focus();
        setAccount(false);
        setDrawer(false);
      }
    }
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [drawer, account]);

  useLayoutEffect(() => {
    if (!drawer) return;
    closeDrawer.current?.focus({ preventScroll: true });
    const media = window.matchMedia("(max-width: 820px)");
    function resize() { if (!media.matches) setDrawer(false); }
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, [drawer]);

  useEffect(() => {
    if (!account) return;
    function outside(event: PointerEvent) {
      if (
        event.target instanceof Node &&
        !accountWrap.current?.contains(event.target) &&
        !settingsButton.current?.contains(event.target)
      ) {
        setAccount(false);
      }
    }
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [account]);

  function navigate(next: NavPageId, destination?: WorkbenchDestination) {
    if (drawer) requestAnimationFrame(() => trigger.current?.focus());
    setDrawer(false);
    setAccount(false);
    onNavigate(next, destination);
  }
  function dismissDrawer() {
    setDrawer(false);
    requestAnimationFrame(() => trigger.current?.focus());
  }

  function renderPage({ id, name, icon: Icon }: typeof adminPages[number]) {
    return <button key={id} className="wb-nav-btn" aria-current={page === id ? "page" : undefined}
      aria-label={name} title={id === "materials" && pendingCount ? name + " · " + pendingCount + " 项待处理" : name} onClick={() => navigate(id)}>
      <Icon size={17} /><span className="wb-label">{name}</span>
      {id === "materials" && pendingCount > 0 && <span className="wb-label ws-count">{pendingCount}</span>}
    </button>;
  }
  const pageName = pages.find(item => item.id === page)?.name;
  const recent = [...history].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)).slice(0, 5);
  const filteredRecent = recent.filter(script => script.title.toLowerCase().includes((recentFilter ?? "").trim().toLowerCase()));
  return (
    <div className="workbench" data-collapsed={collapsed} data-drawer={drawer}>
      {drawer && <button className="wb-scrim" tabIndex={-1} aria-label="收起侧边栏" onClick={dismissDrawer} />}
      <aside ref={sidebar} className="wb-sidebar" aria-label="工作台导航" role={drawer ? "dialog" : undefined}
        aria-modal={drawer || undefined} onKeyDown={event => {
          if (!drawer || event.key !== "Tab") return;
          const controls = Array.from(sidebar.current?.querySelectorAll<HTMLElement>("button, input") ?? []).filter(el => el.getClientRects().length);
          const first = controls[0], last = controls[controls.length - 1];
          if (event.shiftKey && event.target === first) { event.preventDefault(); last?.focus(); }
          if (!event.shiftKey && event.target === last) { event.preventDefault(); first?.focus(); }
        }}>
        <div className="wb-brand">
          <span className="wb-brand-mark" aria-hidden="true"><AudioLines size={21} /></span><strong>Link AI</strong>
          <button className="wb-icon-btn wb-desktop-only" onClick={() => setCollapsed(!collapsed)}
            aria-label={collapsed ? "展开侧栏" : "折叠侧栏"} title={collapsed ? "展开侧栏" : "折叠侧栏"}>
            {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
          </button>
          <button ref={closeDrawer} className="wb-icon-btn wb-mobile-only" aria-label="关闭导航" onClick={dismissDrawer}><X size={18} /></button>
        </div>
        <button className="wb-primary wb-new" aria-label="新建口播文稿" title="新建口播文稿" onClick={() => navigate("create", { kind: "new" })}>
          <Plus size={18} /><span className="wb-label">新建口播文稿</span>
        </button>
        <nav className="wb-navigation" aria-label="主导航">
          {(isAdmin ? studioPages : memberPages).map(renderPage)}
          <div className="wb-recent">
            <div className="wb-recent-head">最近更新
              <button className="wb-icon-btn" aria-label="搜索最近文稿" aria-expanded={recentFilter !== null}
                onClick={() => setRecentFilter(recentFilter === null ? "" : null)}><Search size={15} /></button>
            </div>
            {recentFilter !== null && <input autoFocus aria-label="筛选最近文稿" value={recentFilter} placeholder="搜索最近文稿" onChange={event => setRecentFilter(event.target.value)} />}
            {filteredRecent.map(script => <button key={script.id} title={script.title} aria-label={script.title} className="wb-nav-btn"
              onClick={() => navigate("history", { kind: "script", id: script.id })}><FileText size={15} /><span className="wb-label">{script.title}</span></button>)}
            {!filteredRecent.length && <div className="wb-empty">暂无匹配文稿</div>}
          </div>
          <div className="wb-management">
            <div className="wb-nav-heading">管理</div>
            {isAdmin ? managementPages.map(renderPage) : onOpenMyRules && (
              <button className="wb-nav-btn" aria-label="我的规则" title="我的规则" onClick={() => {
                setDrawer(false);
                setAccount(false);
                onOpenMyRules();
              }}>
                <SlidersHorizontal size={17} /><span className="wb-label">我的规则</span>
              </button>
            )}
          </div>
        </nav>
        <footer className="wb-sidebar-footer">
          <button ref={settingsButton} type="button" className="wb-nav-btn" aria-label="账号设置" aria-expanded={account} title="账号设置" onClick={() => {
            setDrawer(false);
            setAccount(prev => !prev);
            requestAnimationFrame(() => accountButton.current?.focus());
          }}><Settings size={17} /><span className="wb-label">账号设置</span></button>
          <button className="wb-preview" disabled={!apiConnected}
            style={{ ...(!apiConnected && { "--status-success": "var(--text-muted)" }), border: 0, background: "transparent" }}
            title={apiConnected ? "切换写作模式" : engineLabel}
            onClick={() => {
              if (!hasGeminiKey) window.alert("AI 写作尚未启用。");
              else onChangeApiMode?.(live ? "mock" : "live");
            }}>{engineLabel}</button>
        </footer>
      </aside>
      <header className="wb-topbar" inert={drawer}>
        <div className="wb-breadcrumb">
          <button ref={trigger} className="wb-icon-btn wb-mobile-only" aria-label="打开导航" aria-expanded={drawer} onClick={() => { setAccount(false); setDrawer(true); }}><Menu size={19} /></button>
          <strong>{pageName}</strong>
        </div>
        <div className="wb-top-actions">
          <button className="wb-search-trigger" aria-label="打开工作台搜索" onClick={() => { setAccount(false); setSearch(true); }}>
            <Search size={15} /><span>{isAdmin ? "搜索文稿或知识库" : "搜索历史文稿"}</span><kbd>Ctrl K</kbd>
          </button>
          <div ref={accountWrap} className="wb-account-wrap">
            <button ref={accountButton} aria-label={displayName + "账号菜单"} aria-expanded={account} className="wb-account" onClick={() => setAccount(!account)}>
              <span className="wb-avatar">{Array.from(displayName)[0]}</span><span className="wb-label">{displayName}</span><ChevronDown size={14} />
            </button>
            {account && <div className="wb-account-menu" aria-label="账号设置">
              <strong>{displayName}</strong><div>{isAdmin ? "管理员账号" : "成员账号 · " + (clientIp || "局域网")}</div>
              {onChangeOperatorName && <form className="wb-account-nick-form" onSubmit={event => {
                event.preventDefault();
                const name = String(new FormData(event.currentTarget).get("nickname") || "").trim();
                if (name) onChangeOperatorName(name);
              }}>
                <input name="nickname" aria-label="免密昵称" placeholder="免密昵称" defaultValue={operatorName} maxLength={32} required />
                <button className="wb-chip" type="submit">保存昵称</button>
              </form>}
              {onOpenAccountSwitch && <button className="wb-nav-btn" onClick={() => {
                setAccount(false);
                onOpenAccountSwitch();
              }}>切换账号</button>}
              {onSwitchToMember && <button className="wb-nav-btn" onClick={() => {
                setAccount(false);
                void onSwitchToMember();
              }}>退出登录</button>}
              <button className="wb-nav-btn" onClick={() => { setAccount(false); accountButton.current?.focus(); }}>收起菜单<ArrowRight size={14} /></button>
            </div>}
          </div>
        </div>
      </header>
      <main ref={mainRef} className={isHomeAtmosphere ? "wb-main is-home-atmosphere" : "wb-main"} inert={drawer}>{children}</main>
      {search && <SearchModal history={history} kbCategories={kbCategories} isAdmin={isAdmin} onNavigate={navigate} onClose={() => setSearch(false)} />}
    </div>
  );
}
