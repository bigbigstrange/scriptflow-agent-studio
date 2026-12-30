"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  Landmark,
  PackageOpen,
  Lightbulb,
  BookUser,
  MessagesSquare,
  Feather,
  Upload,
  RefreshCw,
  ShieldCheck,
  Search,
  Sparkles,
  Globe,
  FileText,
  SlidersHorizontal,
  Check,
  Merge,
  LoaderCircle,
  ExternalLink,
  Trash2,
} from "lucide-react";
import {
  disableKbV2File,
  fetchKbV2Cards,
  fetchKbV2Dashboard,
  mergeKbV2Cards,
  previewKbV2Selection,
  processKbV2Files,
  refreshKbV2Official,
  registerKbV2Official,
  revokeKbV2Official,
  updateKbV2Card,
  updateKbV2Policy,
  updateKbV2SearchBudget,
  uploadKbFile,
  type KBOverview,
  type KBV2AssetKind,
  type KBV2Card,
  type KBV2CardStatus,
  type KBV2Dashboard,
  type KBV2FileRecord,
  type KBV2ProcessingMode,
  type KBV2SelectionPreview,
  type KBV2Volatility,
} from "@/lib/api-client";
import "@/styles/workbench.css";
import "@/styles/workspace.css";
import "@/styles/kb-v2.css";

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

const ASSET_DEFS: { name: KBV2AssetKind; icon: typeof Landmark; hint: string }[] = [
  { name: "官方与行业", icon: Landmark, hint: "政策、标准与官方参数" },
  { name: "企业与产品", icon: PackageOpen, hint: "公开服务、产品与流程" },
  { name: "专业经验", icon: Lightbulb, hint: "判断方法、避坑与SOP" },
  { name: "真实案例", icon: BookUser, hint: "自动深度脱敏、第三人称" },
  { name: "客户痛点", icon: MessagesSquare, hint: "共性提问与情绪卡点" },
  { name: "表达素材", icon: Feather, hint: "抽象结构，不复用旧事实" },
];

const AUTO_POLICY_KINDS: KBV2AssetKind[] = ["企业与产品", "专业经验", "真实案例", "客户痛点", "表达素材"];

const STATUS_META: Record<KBV2CardStatus, { label: string; tone: "ok" | "info" | "warn" | "danger" | "" }> = {
  active: { label: "已启用", tone: "ok" },
  verify: { label: "待核验", tone: "info" },
  review: { label: "需确认", tone: "warn" },
  quarantined: { label: "已隔离", tone: "danger" },
  disabled: { label: "已停用", tone: "" },
};

const VOLATILITY_LABEL: Record<KBV2Volatility, string> = {
  high: "高易变 · 24h 探活",
  medium: "中易变 · 7天探活",
  low: "低易变 · 30天探活",
};

function ModalShell({
  title,
  drawer,
  onClose,
  children,
}: {
  title: string;
  drawer?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={drawer ? "wb-dialog wb-drawer" : "ws-dialog"}
      style={
        drawer
          ? { margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", borderRadius: 0, width: "min(94vw, 560px)" }
          : undefined
      }
      onCancel={e => {
        e.preventDefault();
        onClose();
      }}
      onClick={e => {
        if (e.target !== e.currentTarget) return;
        const rect = e.currentTarget.getBoundingClientRect();
        if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) {
          onClose();
        }
      }}
    >
      <header className="wb-recent-head">
        <h2>{title}</h2>
        <button type="button" className="wb-icon-btn" aria-label="关闭" onClick={onClose}>
          ×
        </button>
      </header>
      {children}
    </dialog>
  );
}

function UploadDialog({
  defaultMode,
  onClose,
  onDone,
}: {
  defaultMode: KBV2ProcessingMode;
  onClose: () => void;
  onDone: (msg: string) => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [hintKind, setHintKind] = useState("");
  const [mode, setMode] = useState<KBV2ProcessingMode>(defaultMode);
  const [autoProcess, setAutoProcess] = useState(true);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!files.length || busy) return;
    setBusy(true);
    setStatus("");
    try {
      const uploadedIds: string[] = [];
      for (let i = 0; i < files.length; i++) {
        setStatus(`正在上传 ${i + 1}/${files.length} · ${files[i].name}`);
        const res = await uploadKbFile("enterprise", "", files[i]);
        uploadedIds.push(res.uploaded.file_id);
      }
      if (autoProcess && uploadedIds.length) {
        setStatus("上传完成，正在启动结构化分块与提卡…");
        await processKbV2Files(uploadedIds, {
          hint_kind: hintKind,
          processing_mode: mode,
          sync: uploadedIds.length === 1,
        });
      }
      onDone(`已导入 ${uploadedIds.length} 份企业资料${autoProcess ? "并触发智能提卡" : ""}`);
      onClose();
    } catch (err) {
      setStatus(err instanceof Error ? err.message : "上传或整理失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <ModalShell title="上传企业资料" onClose={() => !busy && onClose()}>
      <form style={{ display: "grid", gap: 14 }} onSubmit={handleSubmit}>
        <label className="ws-field">
          选择文件（支持 Word / Excel / CSV / 文字 PDF / PPTX / Markdown / TXT）
          <input
            type="file"
            multiple
            disabled={busy}
            accept=".docx,.xlsx,.csv,.pdf,.pptx,.md,.txt"
            onChange={e => setFiles(Array.from(e.target.files ?? []))}
          />
        </label>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="ws-field">
            知识用途提示
            <select value={hintKind} disabled={busy} onChange={e => setHintKind(e.target.value)}>
              <option value="">AI 自动识别 6 类（推荐）</option>
              {ASSET_DEFS.map(a => (
                <option key={a.name} value={a.name}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <label className="ws-field">
            整理模型路线
            <select value={mode} disabled={busy} onChange={e => setMode(e.target.value as KBV2ProcessingMode)}>
              <option value="cloud_flash">本机硬脱敏 + Flash 精准分卡（0 搜索额度）</option>
              <option value="local_ollama">纯本机 Ollama 离线模式（0 外发）</option>
            </select>
          </label>
        </div>
        <label className="ws-check">
          <input type="checkbox" checked={autoProcess} disabled={busy} onChange={e => setAutoProcess(e.target.checked)} />
          上传后立即语义分块、前置硬安检并生成 6 类知识卡片（真实案例自动深度脱敏免审）
        </label>
        {status && <p role="status" style={{ fontSize: 13 }}>{status}</p>}
        <div className="ws-actions">
          <button type="button" className="wb-chip" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="submit" className="wb-primary" disabled={busy || !files.length || files.length > 50}>
            {busy ? "处理中…" : `导入并整理${files.length ? `（${files.length} 份）` : ""}`}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}

function PolicyDialog({
  dashboard,
  onClose,
  onSaved,
}: {
  dashboard: KBV2Dashboard;
  onClose: () => void;
  onSaved: (msg: string) => void;
}) {
  const { policy } = dashboard;
  const [kinds, setKinds] = useState<KBV2AssetKind[]>(policy.enabled_kinds);
  const [permission, setPermission] = useState(policy.permission || "企业内部运营知识预授权");
  const [mode, setMode] = useState<KBV2ProcessingMode>(policy.processing_mode);
  const [autoCases, setAutoCases] = useState(policy.auto_anonymize_cases);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function toggleKind(k: KBV2AssetKind) {
    setConfirmed(false);
    setKinds(prev => (prev.includes(k) ? prev.filter(x => x !== k) : [...prev, k]));
  }

  async function save() {
    if (busy || !confirmed) return;
    setBusy(true);
    setError("");
    try {
      const res = await updateKbV2Policy({
        enabled_kinds: kinds,
        permission: permission.trim(),
        processing_mode: mode,
        auto_anonymize_cases: autoCases,
        confirmed: true,
      });
      const extra = res.disabled_cards > 0 ? `，已温和停用取消勾选类别的 ${res.disabled_cards} 张卡片` : "";
      onSaved(`已保存企业知识库策略（第 ${res.policy.version} 版）${extra}`);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <ModalShell title="企业预授权与模型路线" onClose={() => !busy && onClose()}>
      <div style={{ display: "grid", gap: 14 }}>
        <fieldset className="ws-options">
          <legend>允许自动启用的资产类别（官方事实单独走官网核验池）</legend>
          {AUTO_POLICY_KINDS.map(k => (
            <label key={k}>
              <input type="checkbox" checked={kinds.includes(k)} disabled={busy} onChange={() => toggleKind(k)} />
              {k}
            </label>
          ))}
        </fieldset>
        <label className="ws-field">
          分类提卡模型路线
          <select value={mode} disabled={busy} onChange={e => { setMode(e.target.value as KBV2ProcessingMode); setConfirmed(false); }}>
            <option value="cloud_flash">默认：本机硬脱敏 → 云端 Flash 精准提卡（0 Search 额度）</option>
            <option value="local_ollama">纯离线：100% 本机 Ollama（原件与脱敏块均不出内网）</option>
          </select>
        </label>
        <label className="ws-check">
          <input type="checkbox" checked={autoCases} disabled={busy} onChange={e => { setAutoCases(e.target.checked); setConfirmed(false); }} />
          真实案例经本机三层深度匿名化与残余隐私复检通过后，免人工审核直接启用（强制团队第三人称）
        </label>
        <label className="ws-field">
          企业许可依据说明
          <input maxLength={240} value={permission} disabled={busy} onChange={e => { setPermission(e.target.value); setConfirmed(false); }} />
        </label>
        <small>温和策略：仅停用本次取消勾选的类别，仍处于勾选范围内的有效卡片保持启用不受影响。</small>
        <label className="ws-check">
          <input type="checkbox" checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)} />
          我已确认上述预授权范围与模型路线
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="ws-actions">
          <button type="button" className="wb-chip" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="button" className="wb-primary" disabled={busy || !confirmed} onClick={save}>
            {busy ? "保存中…" : "保存设置"}
          </button>
        </div>
      </div>
    </ModalShell>
  );
}

function CardDrawer({
  card,
  onClose,
  onSaved,
}: {
  card: KBV2Card;
  onClose: () => void;
  onSaved: (msg: string) => void;
}) {
  const [kind, setKind] = useState<KBV2AssetKind>(card.kind);
  const [status, setStatus] = useState<KBV2CardStatus>(card.status);
  const [title, setTitle] = useState(card.title);
  const [content, setContent] = useState(card.content);
  const [industry, setIndustry] = useState(card.industry);
  const [market, setMarket] = useState(card.market);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function save() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await updateKbV2Card(card.card_id, { kind, status, title: title.trim(), content: content.trim(), industry: industry.trim(), market: market.trim() });
      onSaved("卡片已更新");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <ModalShell title="知识卡片详情与纠偏" drawer onClose={() => !busy && onClose()}>
      <div style={{ display: "grid", gap: 14, paddingTop: 12 }}>
        <div className="kb2-status-pills">
          <span className="kb2-pill" data-tone={STATUS_META[card.status].tone}>{STATUS_META[card.status].label}</span>
          <span className="kb2-pill">置信度：{card.confidence}</span>
          {card.anonymized && <span className="kb2-pill" data-tone="ok">已深度脱敏</span>}
          {card.case_ownership === "team_third_person" && <span className="kb2-pill" data-tone="info">团队第三人称</span>}
        </div>
        {card.reason && <p role="status" style={{ fontSize: 13, color: "#925412" }}>提示：{card.reason}</p>}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="ws-field">
            资产分类
            <select value={kind} disabled={busy} onChange={e => setKind(e.target.value as KBV2AssetKind)}>
              {ASSET_DEFS.map(a => <option key={a.name} value={a.name}>{a.name}</option>)}
            </select>
          </label>
          <label className="ws-field">
            卡片状态
            <select value={status} disabled={busy} onChange={e => setStatus(e.target.value as KBV2CardStatus)}>
              <option value="active">🟢 已启用</option>
              <option value="review">🟡 需确认</option>
              <option value="verify">🔵 待核验</option>
              <option value="disabled">⚪ 已停用</option>
              <option value="quarantined">🔴 已隔离</option>
            </select>
          </label>
        </div>
        <label className="ws-field">
          卡片标题
          <input value={title} disabled={busy} onChange={e => setTitle(e.target.value)} />
        </label>
        <label className="ws-field">
          卡片正文（写稿时实际调用的精炼知识）
          <textarea rows={6} value={content} disabled={busy} onChange={e => setContent(e.target.value)} />
        </label>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="ws-field">
            所属行业
            <input value={industry} disabled={busy} onChange={e => setIndustry(e.target.value)} />
          </label>
          <label className="ws-field">
            适用地区 / 市场
            <input value={market} placeholder="如 英国 / 中国市场 / 通用" disabled={busy} onChange={e => setMarket(e.target.value)} />
          </label>
        </div>
        <details open>
          <summary>原文位置对照（{card.source_label} · {card.section_path || "正文"} · {card.location || "原文"}）</summary>
          <p className="ws-excerpt ws-text" style={{ marginTop: 8 }}>{card.raw_excerpt || "无原文摘录"}</p>
        </details>
        {error && <p role="alert">{error}</p>}
        <div className="ws-actions">
          <button type="button" className="wb-chip" disabled={busy} onClick={onClose}>取消</button>
          <button type="button" className="wb-primary" disabled={busy || !content.trim()} onClick={save}>
            {busy ? "保存中…" : "保存卡片"}
          </button>
        </div>
      </div>
    </ModalShell>
  );
}

export function KnowledgeBaseView({ onChanged, onNotify }: KnowledgeBaseViewProps) {
  const [dashboard, setDashboard] = useState<KBV2Dashboard | null>(null);
  const [cards, setCards] = useState<KBV2Card[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [mainTab, setMainTab] = useState<"assets" | "official" | "preview">("assets");

  // Tab 1: 知识资产筛选状态
  const [viewMode, setViewMode] = useState<"cards" | "files">("cards");
  const [selectedKind, setSelectedKind] = useState<string>("");
  const [selectedStatus, setSelectedStatus] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState("");
  const [editingCard, setEditingCard] = useState<KBV2Card | null>(null);
  const [mergeSelection, setMergeSelection] = useState<string[]>([]);
  const [selectedFileIds, setSelectedFileIds] = useState<string[]>([]);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [policyOpen, setPolicyOpen] = useState(false);
  const [busyAction, setBusyAction] = useState("");

  // Tab 2: 官方来源
  const [officialUrl, setOfficialUrl] = useState("");
  const [officialHint, setOfficialHint] = useState("");
  const [officialVol, setOfficialVol] = useState<KBV2Volatility>("medium");
  const [dailyLimit, setDailyLimit] = useState(30);
  const [monthlyLimit, setMonthlyLimit] = useState(300);

  // Tab 3: 选材试跑
  const [previewTopic, setPreviewTopic] = useState("");
  const [previewIndustry, setPreviewIndustry] = useState("general");
  const [previewArch, setPreviewArch] = useState("ideal_model_plus_friction");
  const [previewComm, setPreviewComm] = useState("balanced");
  const [previewResult, setPreviewResult] = useState<KBV2SelectionPreview | null>(null);

  const loadAll = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError("");
    try {
      const [dash, cardRes] = await Promise.all([
        fetchKbV2Dashboard(),
        fetchKbV2Cards({ kind: selectedKind, status: selectedStatus, q: searchQuery, limit: 300 }),
      ]);
      setDashboard(dash);
      setCards(cardRes.cards);
      setDailyLimit(dash.search_budget.daily_limit);
      setMonthlyLimit(dash.search_budget.monthly_limit);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载企业知识库失败");
    } finally {
      if (!silent) setLoading(false);
    }
  }, [selectedKind, selectedStatus, searchQuery]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  // 有文件正在后台整理时自动轻轮询
  const processingCount = dashboard?.files.filter(f => f.status === "processing").length ?? 0;
  useEffect(() => {
    if (!processingCount) return;
    const t = window.setInterval(() => void loadAll(true), 3000);
    return () => window.clearInterval(t);
  }, [processingCount, loadAll]);

  async function handleQuickProcess(fileIds: string[], sync = false) {
    if (!fileIds.length || busyAction) return;
    setBusyAction("process");
    try {
      await processKbV2Files(fileIds, { sync });
      setSelectedFileIds([]);
      onNotify?.(sync ? "文件解析与提卡完成" : `已将 ${fileIds.length} 份文件加入整理队列`);
      await loadAll(true);
      onChanged();
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "整理失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleDisableFile(fileId: string) {
    setBusyAction("disable:" + fileId);
    try {
      const res = await disableKbV2File(fileId);
      onNotify?.(`已停用该文件的 ${res.disabled} 张启用卡片`);
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "停用失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleMergeSelected() {
    if (mergeSelection.length < 2) return;
    setBusyAction("merge");
    try {
      await mergeKbV2Cards(mergeSelection);
      setMergeSelection([]);
      onNotify?.("已合并所选卡片");
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "合并失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleRegisterOfficial(url: string, hint = "", vol?: KBV2Volatility) {
    if (!url.trim() || busyAction) return;
    setBusyAction("register_official");
    try {
      const res = await registerKbV2Official(url.trim(), hint.trim(), vol);
      setOfficialUrl("");
      setOfficialHint("");
      onNotify?.(`已直连核验并登记：${res.source.title}（0 Search 额度）`);
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "官网登记失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleRefreshOfficial(sourceId: string) {
    setBusyAction("refresh:" + sourceId);
    try {
      const res = await refreshKbV2Official(sourceId);
      const label =
        res.outcome === "unchanged"
          ? "官网正文指纹未变化（0 模型调用，已续期）"
          : res.outcome === "updated"
            ? "检测到官网正文更新，已自动重抽最新事实"
            : res.outcome === "skipped_fresh"
              ? "在探活有效期内，无需重复抓取"
              : "探活异常，请查看状态";
      onNotify?.(label);
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "探活失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleRevokeOfficial(sourceId: string) {
    setBusyAction("revoke:" + sourceId);
    try {
      await revokeKbV2Official(sourceId);
      onNotify?.("已撤回该官网来源，停止新引用");
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "撤回失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleSaveBudget() {
    setBusyAction("budget");
    try {
      await updateKbV2SearchBudget(dailyLimit, monthlyLimit);
      onNotify?.("已更新 Search API 预算上限");
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "更新失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleRunPreview(e: React.FormEvent) {
    e.preventDefault();
    if (!previewTopic.trim() || busyAction) return;
    setBusyAction("preview");
    try {
      const res = await previewKbV2Selection({
        topic: previewTopic.trim(),
        industry: previewIndustry,
        architecture: previewArch,
        commercial_mode: previewComm,
      });
      setPreviewResult(res);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "选材试跑失败");
    } finally {
      setBusyAction("");
    }
  }

  if (loading && !dashboard) {
    return (
      <section className="ws-page">
        <p className="wb-empty" role="status">正在加载企业知识库…</p>
      </section>
    );
  }

  const stats = dashboard?.stats;
  const policy = dashboard?.policy;
  const budget = dashboard?.search_budget;
  const files: KBV2FileRecord[] = (dashboard?.files ?? []).filter(f =>
    !searchQuery.trim() || f.name.toLowerCase().includes(searchQuery.trim().toLowerCase())
  );

  return (
    <section className="ws-page library-page">
      <header className="ws-main-head">
        <div>
          <h1>
            企业知识库 <small>{stats?.by_status.active ?? 0} 张已启用卡片 · {dashboard?.files.length ?? 0} 份原件</small>
          </h1>
        </div>
        <div className="ws-actions">
          <button type="button" className="wb-icon-btn" aria-label="刷新知识库" onClick={() => void loadAll()}>
            <RefreshCw size={16} />
          </button>
          <button type="button" className="wb-primary" onClick={() => setUploadOpen(true)}>
            <Upload size={15} />上传资料
          </button>
        </div>
      </header>

      {/* 顶栏状态条：预授权 + 模型路线 */}
      {policy && (
        <div className="kb2-status-bar">
          <div className="kb2-status-pills">
            <span className="kb2-pill" data-tone="ok">
              <ShieldCheck size={13} />预授权已开（{policy.enabled_kinds.length} 类）
            </span>
            <span className="kb2-pill" data-tone="info">
              {policy.processing_mode === "cloud_flash" ? "本机硬脱敏 + Flash 精准分卡" : "纯本机 Ollama 离线"}
            </span>
            {policy.auto_anonymize_cases && <span className="kb2-pill" data-tone="ok">真实案例自动脱敏免审</span>}
            {processingCount > 0 && (
              <span className="kb2-pill" data-tone="warn">
                <LoaderCircle size={13} />{processingCount} 份后台整理中…
              </span>
            )}
          </div>
          <button type="button" className="wb-chip" onClick={() => setPolicyOpen(true)}>
            <SlidersHorizontal size={14} />管理授权与模型
          </button>
        </div>
      )}

      {error && <p role="alert">{error}</p>}

      {/* 极简 3-Tab 主导航 */}
      <div className="ws-tabs" role="tablist" aria-label="企业知识库视图">
        <button type="button" role="tab" aria-pressed={mainTab === "assets"} onClick={() => setMainTab("assets")}>
          知识资产（{stats?.by_status.total ?? 0}）
        </button>
        <button type="button" role="tab" aria-pressed={mainTab === "official"} onClick={() => setMainTab("official")}>
          官方来源（{dashboard?.official_sources.length ?? 0}）
        </button>
        <button type="button" role="tab" aria-pressed={mainTab === "preview"} onClick={() => setMainTab("preview")}>
          选材试跑
        </button>
      </div>

      {/* Tab 1: 知识资产 */}
      {mainTab === "assets" && (
        <div style={{ display: "grid", gap: 16 }}>
          <div className="kb2-asset-grid" aria-label="六大知识资产分类">
            {ASSET_DEFS.map(({ name, icon: Icon, hint }) => {
              const s = stats?.by_kind[name];
              const active = selectedKind === name;
              return (
                <button
                  key={name}
                  type="button"
                  className="kb2-asset-card"
                  aria-pressed={active}
                  title={hint}
                  onClick={() => setSelectedKind(active ? "" : name)}
                >
                  <span className="kb2-asset-icon"><Icon size={18} /></span>
                  <span className="kb2-asset-meta">
                    <strong>{name}</strong>
                    <small>{s?.active ?? 0} 已启用 · {hint}</small>
                  </span>
                  <span className="kb2-asset-count">{s?.total ?? 0}</span>
                  {active && <Check size={14} />}
                </button>
              );
            })}
          </div>

          <div className="kb2-toolbar">
            <div className="ws-tabs">
              <button type="button" aria-pressed={viewMode === "cards"} onClick={() => setViewMode("cards")}>
                按卡片查看
              </button>
              <button type="button" aria-pressed={viewMode === "files"} onClick={() => setViewMode("files")}>
                按文件查看（{dashboard?.files.length ?? 0}）
              </button>
            </div>
            {viewMode === "cards" && (
              <div className="kb2-status-pills">
                {[
                  ["", "全部"],
                  ["active", "已启用"],
                  ["review", "需确认"],
                  ["verify", "待核验"],
                  ["quarantined", "已隔离"],
                  ["disabled", "已停用"],
                ].map(([code, label]) => (
                  <button
                    key={code}
                    type="button"
                    className="wb-chip"
                    style={selectedStatus === code ? { borderColor: "var(--accent)", color: "var(--accent)", fontWeight: 600 } : undefined}
                    onClick={() => setSelectedStatus(code)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="library-filters">
            <label>
              <Search size={15} />
              <input
                type="search"
                placeholder={viewMode === "cards" ? "搜索卡片标题、正文、章节或来源…" : "搜索文件名…"}
                value={searchQuery}
                onChange={e => setSearchQuery(e.target.value)}
              />
            </label>
            {viewMode === "cards" && mergeSelection.length >= 2 && (
              <button type="button" className="wb-primary" disabled={!!busyAction} onClick={handleMergeSelected}>
                <Merge size={14} />合并所选 {mergeSelection.length} 张卡片
              </button>
            )}
            {viewMode === "files" && selectedFileIds.length > 0 && (
              <button
                type="button"
                className="wb-primary"
                disabled={!!busyAction}
                onClick={() => void handleQuickProcess(selectedFileIds, selectedFileIds.length === 1)}
              >
                <Sparkles size={14} />一键整理选中（{selectedFileIds.length} 份）
              </button>
            )}
          </div>

          {viewMode === "cards" ? (
            <div className="kb2-card-feed">
              {cards.map(card => {
                const sm = STATUS_META[card.status];
                const checked = mergeSelection.includes(card.card_id);
                return (
                  <article key={card.card_id} className="kb2-card-item">
                    <div className="kb2-card-head">
                      <input
                        type="checkbox"
                        aria-label={`选择卡片 ${card.title}`}
                        checked={checked}
                        onChange={e =>
                          setMergeSelection(prev =>
                            e.target.checked ? [...prev, card.card_id] : prev.filter(id => id !== card.card_id)
                          )
                        }
                      />
                      <span className="kb2-pill" data-tone={sm.tone}>{sm.label}</span>
                      <span className="kb2-pill">{card.kind}</span>
                      {card.industry && card.industry !== "通用" && <span className="kb2-pill">{card.industry}</span>}
                      {card.market && <span className="kb2-pill">{card.market}</span>}
                      {card.anonymized && <span className="kb2-pill" data-tone="ok">已脱敏</span>}
                      <span className="kb2-card-title">{card.title}</span>
                    </div>
                    <p className="kb2-card-body">{card.content}</p>
                    <div className="kb2-card-foot">
                      <span>
                        {card.source_label}
                        {card.section_path ? ` · ${card.section_path}` : ""}
                        {card.location ? ` · ${card.location}` : ""}
                      </span>
                      <div className="kb2-card-actions">
                        <button type="button" className="wb-chip" onClick={() => setEditingCard(card)}>
                          原文对照 / 编辑
                        </button>
                        {card.status === "review" && (
                          <button
                            type="button"
                            className="wb-primary"
                            onClick={async () => {
                              await updateKbV2Card(card.card_id, { status: "active" });
                              onNotify?.("卡片已启用");
                              await loadAll(true);
                            }}
                          >
                            一键启用
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                );
              })}
              {!cards.length && (
                <p className="wb-empty">
                  当前筛选下暂无知识卡片。你可以点击右上角「上传资料」，或切换到「按文件查看」先挑 3–5 份混杂文档做小样本提卡。
                </p>
              )}
            </div>
          ) : (
            <div className="ws-list">
              {files.slice(0, 80).map(file => {
                const canRun = (dashboard?.supported_extensions ?? []).includes(file.extension);
                const picked = selectedFileIds.includes(file.file_id);
                return (
                  <div key={file.file_id} className="library-row">
                    <input
                      type="checkbox"
                      disabled={!canRun || file.status === "processing"}
                      checked={picked}
                      onChange={e =>
                        setSelectedFileIds(prev =>
                          e.target.checked ? [...prev, file.file_id] : prev.filter(id => id !== file.file_id)
                        )
                      }
                    />
                    <div className="library-name" style={{ cursor: "default" }}>
                      <FileText size={18} />
                      <span className="ws-title">
                        <strong>{file.name}</strong>
                        <small>
                          {file.extension.toUpperCase()} · {file.industry} · {file.block_count} 块 → {file.active_count} 启用 / {file.card_count} 卡
                          {file.error ? ` · 失败：${file.error}` : ""}
                        </small>
                      </span>
                    </div>
                    <span
                      className="ws-tag"
                      data-tone={file.status === "ready" ? "ok" : file.status === "processing" ? "wait" : ""}
                    >
                      {file.status === "ready"
                        ? "已提卡"
                        : file.status === "processing"
                          ? "整理中"
                          : file.status === "failed"
                            ? "失败"
                            : "未整理"}
                    </span>
                    {canRun && (
                      <button
                        type="button"
                        className="wb-chip"
                        disabled={!!busyAction || file.status === "processing"}
                        onClick={() => void handleQuickProcess([file.file_id], true)}
                      >
                        {file.status === "ready" ? "重新提卡" : "一键提卡"}
                      </button>
                    )}
                    {file.active_count > 0 && (
                      <button
                        type="button"
                        className="wb-chip"
                        disabled={!!busyAction}
                        onClick={() => void handleDisableFile(file.file_id)}
                      >
                        停用
                      </button>
                    )}
                  </div>
                );
              })}
              {!files.length && <p className="wb-empty">暂无文件记录</p>}
            </div>
          )}
        </div>
      )}

      {/* Tab 2: 官方来源与省 Search 额度控制 */}
      {mainTab === "official" && (
        <div style={{ display: "grid", gap: 16 }}>
          {budget && (
            <div className="kb2-budget-bar">
              <div className="kb2-budget-row">
                <strong>Search API 省额度护栏（已知官网直连探活与公开缓存均 0 消耗）</strong>
                <div className="kb2-status-pills">
                  <span className="kb2-pill" data-tone={budget.degraded ? "danger" : "ok"}>
                    今日搜索：{budget.today_used} / {budget.daily_limit}
                  </span>
                  <span className="kb2-pill" data-tone={budget.degraded ? "danger" : "info"}>
                    本月搜索：{budget.month_used} / {budget.monthly_limit}
                  </span>
                  <span className="kb2-pill" data-tone="ok">本月免费直连命中：{budget.direct_fetch_hits_month} 次</span>
                  <span className="kb2-pill" data-tone="ok">本月公开缓存省额：{budget.cache_hits_month} 次</span>
                </div>
              </div>
              <div className="kb2-budget-row">
                <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                  <label style={{ fontSize: 13 }}>
                    日上限
                    <input
                      type="number"
                      min={0}
                      max={5000}
                      value={dailyLimit}
                      onChange={e => setDailyLimit(Number(e.target.value))}
                      style={{ width: 78, marginLeft: 6 }}
                      className="wb-field"
                    />
                  </label>
                  <label style={{ fontSize: 13 }}>
                    月上限
                    <input
                      type="number"
                      min={0}
                      max={50000}
                      value={monthlyLimit}
                      onChange={e => setMonthlyLimit(Number(e.target.value))}
                      style={{ width: 88, marginLeft: 6 }}
                      className="wb-field"
                    />
                  </label>
                  <button type="button" className="wb-chip" disabled={!!busyAction} onClick={handleSaveBudget}>
                    保存预算上限
                  </button>
                </div>
                <small>触达上限后写稿自动降级为仅用本地已核验库，绝不超额扣费。</small>
              </div>
            </div>
          )}

          <form
            className="kb2-official-form"
            onSubmit={e => {
              e.preventDefault();
              void handleRegisterOfficial(officialUrl, officialHint, officialVol);
            }}
          >
            <input
              type="url"
              className="wb-field"
              placeholder="粘贴公开 HTTPS 官网链接（自动直连抓取正文并预填事实卡，0 Search 额度）"
              value={officialUrl}
              disabled={!!busyAction}
              onChange={e => setOfficialUrl(e.target.value)}
            />
            <input
              type="text"
              className="wb-field"
              placeholder="重点关注主题（选填，如 留位费 / 冬季续航）"
              value={officialHint}
              disabled={!!busyAction}
              onChange={e => setOfficialHint(e.target.value)}
            />
            <select
              className="wb-field"
              value={officialVol}
              disabled={!!busyAction}
              onChange={e => setOfficialVol(e.target.value as KBV2Volatility)}
            >
              <option value="high">高易变 · 24h探活</option>
              <option value="medium">中易变 · 7天探活</option>
              <option value="low">低易变 · 30天探活</option>
            </select>
            <button type="submit" className="wb-primary" disabled={!!busyAction || !officialUrl.trim()}>
              <Globe size={14} />{busyAction === "register_official" ? "抓取中…" : "一键登记"}
            </button>
          </form>

          {!!dashboard?.candidate_urls.length && (
            <details className="wb-panel" style={{ padding: 14 }}>
              <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                从上传文档中自动发现的候选官网链接（{dashboard.candidate_urls.length} 个）
              </summary>
              <div style={{ display: "grid", gap: 8, marginTop: 10 }}>
                {dashboard.candidate_urls.slice(0, 15).map(item => (
                  <div key={item.url} className="kb2-budget-row" style={{ fontSize: 13 }}>
                    <span style={{ overflowWrap: "anywhere" }}>
                      <strong>{item.domain}</strong> · {item.url} <small>（来自 {item.file_name}）</small>
                    </span>
                    <button
                      type="button"
                      className="wb-chip"
                      disabled={!!busyAction}
                      onClick={() => void handleRegisterOfficial(item.url, item.section_path, "medium")}
                    >
                      一键登记
                    </button>
                  </div>
                ))}
              </div>
            </details>
          )}

          <div className="kb2-card-feed">
            {(dashboard?.official_sources ?? []).map(src => (
              <article key={src.source_id} className="kb2-card-item">
                <div className="kb2-card-head">
                  <span className="kb2-pill" data-tone={src.status === "valid" ? "ok" : src.status === "changed" ? "warn" : "danger"}>
                    {src.status === "valid" ? "原文有效" : src.status === "changed" ? "官网已变更" : "待核验"}
                  </span>
                  <span className="kb2-pill">{VOLATILITY_LABEL[src.volatility]}</span>
                  <span className="kb2-pill">{src.region} · {src.edition}</span>
                  <span className="kb2-card-title">{src.title}</span>
                </div>
                <p className="kb2-card-body">{src.core_fact}</p>
                {(src.preconditions || src.forbidden_extrapolation) && (
                  <small>
                    {src.preconditions && `前提：${src.preconditions} `}
                    {src.forbidden_extrapolation && `｜ 严禁外推：${src.forbidden_extrapolation}`}
                  </small>
                )}
                <div className="kb2-card-foot">
                  <a href={src.url} target="_blank" rel="noreferrer" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <ExternalLink size={12} />{src.domain} · 上次探活 {new Date(src.checked_at).toLocaleString("zh-CN")}
                  </a>
                  <div className="kb2-card-actions">
                    <button type="button" className="wb-chip" disabled={!!busyAction} onClick={() => void handleRefreshOfficial(src.source_id)}>
                      <RefreshCw size={13} />立即探活
                    </button>
                    <button type="button" className="wb-chip" disabled={!!busyAction} onClick={() => void handleRevokeOfficial(src.source_id)}>
                      <Trash2 size={13} />撤回
                    </button>
                  </div>
                </div>
              </article>
            ))}
            {!(dashboard?.official_sources.length) && (
              <p className="wb-empty">尚未登记官网原页。粘贴任意公开官网链接即可免费直连抓取与指纹探活。</p>
            )}
          </div>
        </div>
      )}

      {/* Tab 3: 选材试跑 */}
      {mainTab === "preview" && (
        <div style={{ display: "grid", gap: 16 }}>
          <form className="kb2-preview-form" onSubmit={handleRunPreview}>
            <label className="ws-field">
              输入测试选题（0 写稿费用，实时查看双路混合召回与注入契约）
              <input
                type="text"
                placeholder="例如：准备去 UCL 读一年硕士，家庭算预算哪些钱容易算重？"
                value={previewTopic}
                onChange={e => setPreviewTopic(e.target.value)}
              />
            </label>
            <div className="kb2-preview-row">
              <label className="ws-field">
                模拟 IP 行业
                <select value={previewIndustry} onChange={e => setPreviewIndustry(e.target.value)}>
                  <option value="general">全领域通用</option>
                  <option value="study_abroad">留学教育</option>
                  <option value="automotive">汽车</option>
                  <option value="real_estate">装修 / 房产</option>
                  <option value="business">企业咨询 / 电商</option>
                </select>
              </label>
              <label className="ws-field">
                口播架构类型（决定配额）
                <select value={previewArch} onChange={e => setPreviewArch(e.target.value)}>
                  <option value="ideal_model_plus_friction">深度算账 / 专业拆解（4–5 张）</option>
                  <option value="slap_rebuttal_move">反常识避坑 / 短平快（≤ 3 张）</option>
                  <option value="scene_freeze_reversal">真实案例反转（3–4 张）</option>
                </select>
              </label>
              <label className="ws-field">
                商业浓度
                <select value={previewComm} onChange={e => setPreviewComm(e.target.value)}>
                  <option value="pure_dry">纯干货（不调用企业产品卡）</option>
                  <option value="balanced">均衡（自然体现能力）</option>
                  <option value="conversion">信任 / 获客转化</option>
                </select>
              </label>
            </div>
            <div className="ws-actions">
              <small>采用 BM25 关键词 + 本机 qwen3-embedding:0.6b 语义向量双路融合，自动过滤跨行业与弱相关卡片。</small>
              <button type="submit" className="wb-primary" disabled={!!busyAction || !previewTopic.trim()}>
                <Sparkles size={14} />{busyAction === "preview" ? "试跑中…" : "运行选材试跑"}
              </button>
            </div>
          </form>

          {previewResult && (
            <div style={{ display: "grid", gap: 14 }}>
              <div className="kb2-status-bar">
                <div className="kb2-status-pills">
                  <span className="kb2-pill" data-tone="info">架构策略：{previewResult.architecture_profile}</span>
                  <span className="kb2-pill" data-tone="ok">入选 {previewResult.selected.length} 张卡片</span>
                  <span className="kb2-pill" data-tone={previewResult.used_vector ? "ok" : "warn"}>
                    {previewResult.used_vector ? "已启用本地语义向量融合" : "仅词法召回（待生成向量）"}
                  </span>
                  <span className="kb2-pill">已拦截弱相关/超额 {previewResult.dropped_count} 张</span>
                </div>
              </div>

              <div className="kb2-card-feed">
                {previewResult.selected.map((item, idx) => (
                  <article key={item.card.card_id} className="kb2-card-item">
                    <div className="kb2-card-head">
                      <span className="kb2-pill" data-tone="info">#{idx + 1}</span>
                      <span className="kb2-pill">{item.card.kind}</span>
                      <span className="kb2-pill">综合分 {item.score}（词法 {item.lexical_score} / 向量 {item.vector_score}）</span>
                      <span className="kb2-card-title">{item.card.title}</span>
                    </div>
                    <p className="kb2-card-body">{item.card.content}</p>
                    <small>写稿使用契约：{item.usage_rule}</small>
                  </article>
                ))}
                {!previewResult.selected.length && (
                  <p className="wb-empty">当前选题未命中任何高相关卡片（宁缺毋滥，防止跨行业或弱相关串台）。</p>
                )}
              </div>

              {previewResult.briefing && (
                <details open className="wb-panel" style={{ padding: 14 }}>
                  <summary style={{ cursor: "pointer", fontWeight: 600 }}>即将注入给写稿模型的《本次写稿证据与边界简报》</summary>
                  <pre className="kb2-briefing" style={{ marginTop: 10 }}>{previewResult.briefing}</pre>
                </details>
              )}
            </div>
          )}
        </div>
      )}

      {uploadOpen && policy && (
        <UploadDialog
          defaultMode={policy.processing_mode}
          onClose={() => setUploadOpen(false)}
          onDone={msg => {
            onNotify?.(msg);
            void loadAll(true);
            onChanged();
          }}
        />
      )}
      {policyOpen && dashboard && (
        <PolicyDialog
          dashboard={dashboard}
          onClose={() => setPolicyOpen(false)}
          onSaved={msg => {
            onNotify?.(msg);
            void loadAll(true);
          }}
        />
      )}
      {editingCard && (
        <CardDrawer
          card={editingCard}
          onClose={() => setEditingCard(null)}
          onSaved={msg => {
            onNotify?.(msg);
            void loadAll(true);
          }}
        />
      )}
    </section>
  );
}
