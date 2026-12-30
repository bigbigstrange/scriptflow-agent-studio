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
  enableKbV2CardsBatch,
  fetchKbV2Cards,
  fetchKbV2Dashboard,
  mergeKbV2Cards,
  processKbV2Files,
  refreshKbV2Official,
  registerKbV2Official,
  revokeKbV2Official,
  updateKbV2Card,
  updateKbV2Policy,
  updateKbV2SearchBudget,
  uploadKbFile,
  verifyKbV2Card,
  type KBOverview,
  type KBV2AssetKind,
  type KBV2Card,
  type KBV2CardStatus,
  type KBV2Dashboard,
  type KBV2FileRecord,
  type KBV2ProcessingMode,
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
  const [verifyUrl, setVerifyUrl] = useState(String(card.structured?.source_url || ""));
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

  async function runVerify() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const res = await verifyKbV2Card(card.card_id, verifyUrl.trim());
      onSaved(res.message);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "核验失败");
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
        {card.status === "verify" && (
          <div className="wb-panel" style={{ padding: 12, display: "grid", gap: 8 }}>
            <label className="ws-field">
              指定官网核验链接（留空则自动匹配文档内官网或走省额度核验）
              <input
                type="url"
                placeholder="https://...（选填）"
                value={verifyUrl}
                disabled={busy}
                onChange={e => setVerifyUrl(e.target.value)}
              />
            </label>
            <div className="ws-actions">
              <button type="button" className="wb-primary" disabled={busy} onClick={runVerify}>
                <Globe size={14} />{busy ? "正在核验官网…" : "一键核验并启用"}
              </button>
            </div>
          </div>
        )}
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
  const [mainTab, setMainTab] = useState<"assets" | "official">("assets");

  // Tab 1: 知识资产筛选状态
  const [viewMode, setViewMode] = useState<"cards" | "files">("cards");
  const [selectedKind, setSelectedKind] = useState<string>("");
  const [selectedStatus, setSelectedStatus] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState("");
  const [editingCard, setEditingCard] = useState<KBV2Card | null>(null);
  const [selectedCardIds, setSelectedCardIds] = useState<string[]>([]);
  const [selectedFileIds, setSelectedFileIds] = useState<string[]>([]);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [policyOpen, setPolicyOpen] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  const [verifyingCardIds, setVerifyingCardIds] = useState<string[]>([]);
  const [enablingCardIds, setEnablingCardIds] = useState<string[]>([]);
  const [batchVerifyProgress, setBatchVerifyProgress] = useState<{
    current: number;
    total: number;
    title: string;
    ok: number;
    failed: number;
  } | null>(null);
  const stopVerifyRef = useRef(false);

  // Tab 2: 官方来源（默认 AI 自动识别探活周期，不强制手选）
  const [officialUrl, setOfficialUrl] = useState("");
  const [officialHint, setOfficialHint] = useState("");
  const [officialVol, setOfficialVol] = useState<"" | KBV2Volatility>("");
  const [selectedCandidateUrls, setSelectedCandidateUrls] = useState<string[]>([]);
  const [dailyLimit, setDailyLimit] = useState(30);
  const [monthlyLimit, setMonthlyLimit] = useState(300);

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

  useEffect(() => {
    setSelectedCardIds([]);
  }, [selectedKind, selectedStatus, viewMode]);

  async function handleVerifyOneCard(cardId: string) {
    if (verifyingCardIds.includes(cardId) || batchVerifyProgress) return;
    setVerifyingCardIds(prev => [...prev, cardId]);
    try {
      const res = await verifyKbV2Card(cardId);
      onNotify?.(res.message);
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "核验失败");
    } finally {
      setVerifyingCardIds(prev => prev.filter(id => id !== cardId));
    }
  }

  async function handleVerifyListSequentially(targetCards: KBV2Card[]) {
    if (!targetCards.length || batchVerifyProgress) return;
    stopVerifyRef.current = false;
    let ok = 0;
    let failed = 0;
    let stopped = false;
    let firstErr = "";

    for (let i = 0; i < targetCards.length; i++) {
      if (stopVerifyRef.current) {
        stopped = true;
        break;
      }
      const card = targetCards[i];
      setBatchVerifyProgress({
        current: i + 1,
        total: targetCards.length,
        title: card.title,
        ok,
        failed,
      });
      setVerifyingCardIds(prev => (prev.includes(card.card_id) ? prev : [...prev, card.card_id]));
      try {
        await verifyKbV2Card(card.card_id);
        ok += 1;
      } catch (err) {
        failed += 1;
        if (!firstErr) firstErr = err instanceof Error ? err.message : "核验失败";
      } finally {
        setVerifyingCardIds(prev => prev.filter(id => id !== card.card_id));
      }
      await loadAll(true);
    }

    setBatchVerifyProgress(null);
    setSelectedCardIds([]);
    const errPart = failed > 0 ? `，失败 ${failed} 张${firstErr ? `（${firstErr}）` : ""}` : "";
    if (stopped) {
      onNotify?.(`已停止核验：已逐个核验并启用 ${ok} 张${errPart}`);
    } else {
      onNotify?.(`已完成逐个核验并启用 ${ok} 张卡片${errPart}`);
    }
  }

  async function handleEnableOneCard(cardId: string) {
    if (enablingCardIds.includes(cardId) || busyAction === "enable_batch") return;
    setEnablingCardIds(prev => [...prev, cardId]);
    try {
      await updateKbV2Card(cardId, { status: "active" });
      onNotify?.("卡片已启用");
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "启用失败");
    } finally {
      setEnablingCardIds(prev => prev.filter(id => id !== cardId));
    }
  }

  async function handleEnableBatch(targetCards: KBV2Card[]) {
    if (!targetCards.length || busyAction === "enable_batch" || batchVerifyProgress) return;
    const hasQuarantined = targetCards.some(c => c.status === "quarantined");
    if (
      hasQuarantined &&
      !window.confirm(`所选范围包含已隔离（可能含敏感/未脱敏信息）卡片，确认要一键启用这 ${targetCards.length} 张卡片吗？`)
    ) {
      return;
    }
    setBusyAction("enable_batch");
    try {
      const res = await enableKbV2CardsBatch(targetCards.map(c => c.card_id));
      setSelectedCardIds([]);
      onNotify?.(`已一键启用 ${res.enabled} 张卡片并生成语义索引`);
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "批量启用失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleMergeSelected() {
    if (selectedCardIds.length < 2 || busyAction) return;
    setBusyAction("merge");
    try {
      await mergeKbV2Cards(selectedCardIds);
      setSelectedCardIds([]);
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
    setBusyAction("register:" + url);
    try {
      const res = await registerKbV2Official(url.trim(), hint.trim(), vol);
      setOfficialUrl("");
      setOfficialHint("");
      setSelectedCandidateUrls(prev => prev.filter(u => u !== url));
      onNotify?.(`已直连登记：${res.source.title}（AI 判定 ${VOLATILITY_LABEL[res.source.volatility]}，0 Search 额度）`);
      await loadAll(true);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "官网登记失败");
    } finally {
      setBusyAction("");
    }
  }

  async function handleBatchRegisterCandidates() {
    if (!selectedCandidateUrls.length || busyAction) return;
    setBusyAction("batch_official");
    let ok = 0;
    let firstErr = "";
    try {
      const candMap = new Map((dashboard?.candidate_urls ?? []).map(c => [c.url, c]));
      for (const url of selectedCandidateUrls) {
        try {
          const item = candMap.get(url);
          await registerKbV2Official(url, item?.section_path ?? "", undefined);
          ok += 1;
        } catch (err) {
          if (!firstErr) firstErr = err instanceof Error ? err.message : "部分链接登记失败";
        }
      }
      setSelectedCandidateUrls([]);
      onNotify?.(`已批量直连登记 ${ok} 个官网来源（AI 自动识别探活周期，0 Search 额度）${firstErr ? `；部分失败：${firstErr}` : ""}`);
      await loadAll(true);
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
  const listVerifyCards = cards.filter(c => c.status === "verify");
  const selectedVerifyCards = listVerifyCards.filter(c => selectedCardIds.includes(c.card_id));
  const verifyTargets = selectedVerifyCards.length > 0 ? selectedVerifyCards : listVerifyCards;

  const selectedNonActiveCards = cards.filter(c => selectedCardIds.includes(c.card_id) && c.status !== "active");
  const listNonActiveCards =
    selectedStatus === "quarantined"
      ? cards.filter(c => c.status !== "active")
      : cards.filter(c => c.status !== "active" && c.status !== "quarantined");
  const enableTargets = selectedNonActiveCards.length > 0 ? selectedNonActiveCards : listNonActiveCards;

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

      {/* 极简 2-Tab 主导航 */}
      <div className="ws-tabs" role="tablist" aria-label="企业知识库视图">
        <button type="button" role="tab" aria-pressed={mainTab === "assets"} onClick={() => setMainTab("assets")}>
          知识资产（{stats?.by_status.total ?? 0}）
        </button>
        <button type="button" role="tab" aria-pressed={mainTab === "official"} onClick={() => setMainTab("official")}>
          官方来源（{dashboard?.official_sources.length ?? 0}）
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
            {viewMode === "cards" && verifyTargets.length > 0 && !batchVerifyProgress && (
              <button
                type="button"
                className="wb-primary"
                disabled={busyAction === "enable_batch"}
                onClick={() => void handleVerifyListSequentially(verifyTargets)}
              >
                <Globe size={14} />
                {selectedVerifyCards.length > 0
                  ? `一键核验选中（${selectedVerifyCards.length} 张）`
                  : `一键核验全部待核验（${listVerifyCards.length} 张）`}
              </button>
            )}
            {viewMode === "cards" && enableTargets.length > 0 && !batchVerifyProgress && (
              <button
                type="button"
                className="wb-chip"
                style={{ borderColor: "var(--accent)", color: "var(--accent)", fontWeight: 600 }}
                disabled={busyAction === "enable_batch"}
                onClick={() => void handleEnableBatch(enableTargets)}
              >
                <Check size={14} />
                {busyAction === "enable_batch"
                  ? "一键启用中…"
                  : selectedNonActiveCards.length > 0
                    ? `一键启用选中（${selectedNonActiveCards.length} 张）`
                    : `一键启用本列表（${listNonActiveCards.length} 张）`}
              </button>
            )}
            {viewMode === "cards" && selectedCardIds.length >= 2 && !batchVerifyProgress && (
              <button type="button" className="wb-chip" disabled={!!busyAction} onClick={handleMergeSelected}>
                <Merge size={14} />合并所选 {selectedCardIds.length} 张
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

          {viewMode === "cards" && batchVerifyProgress && (
            <div className="kb2-status-bar" role="status">
              <div className="kb2-status-pills">
                <span className="kb2-pill" data-tone="info">
                  <LoaderCircle size={13} />
                  正在逐个核验 {batchVerifyProgress.current}/{batchVerifyProgress.total} · {batchVerifyProgress.title}
                </span>
                <span className="kb2-pill" data-tone="ok">已启用 {batchVerifyProgress.ok} 张</span>
                {batchVerifyProgress.failed > 0 && (
                  <span className="kb2-pill" data-tone="warn">失败 {batchVerifyProgress.failed} 张</span>
                )}
              </div>
              <button
                type="button"
                className="wb-chip"
                onClick={() => {
                  stopVerifyRef.current = true;
                  onNotify?.("正在停止，当前卡片核验完成后即中止…");
                }}
              >
                停止核验
              </button>
            </div>
          )}

          {viewMode === "cards" ? (
            <div className="kb2-card-feed">
              {cards.map(card => {
                const sm = STATUS_META[card.status];
                const checked = selectedCardIds.includes(card.card_id);
                const isVerifying = verifyingCardIds.includes(card.card_id);
                const isEnabling = enablingCardIds.includes(card.card_id);
                return (
                  <article key={card.card_id} className="kb2-card-item">
                    <div className="kb2-card-head">
                      <input
                        type="checkbox"
                        aria-label={`选择卡片 ${card.title}`}
                        checked={checked}
                        onChange={e =>
                          setSelectedCardIds(prev =>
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
                        {card.status === "verify" && (
                          <button
                            type="button"
                            className="wb-primary"
                            disabled={isVerifying || !!batchVerifyProgress || busyAction === "enable_batch"}
                            onClick={() => void handleVerifyOneCard(card.card_id)}
                          >
                            <Globe size={13} />{isVerifying ? "核验中…" : "一键核验"}
                          </button>
                        )}
                        {(card.status === "review" || card.status === "disabled") && (
                          <button
                            type="button"
                            className="wb-primary"
                            disabled={isEnabling || busyAction === "enable_batch"}
                            onClick={() => void handleEnableOneCard(card.card_id)}
                          >
                            <Check size={13} />{isEnabling ? "启用中…" : "一键启用"}
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                );
              })}
              {!cards.length && (
                <p className="wb-empty">
                  当前筛选下暂无知识卡片。你可以点击右上角「上传资料」，或切换到「按文件查看」选择文档一键提卡。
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

      {/* Tab 2: 官方来源（与知识资产「官方与行业」实时联动） */}
      {mainTab === "official" && (
        <div style={{ display: "grid", gap: 16 }}>
          <div className="kb2-status-bar">
            <span>
              本页与 <strong>「知识资产 → 官方与行业」</strong> 实时联动：待核验卡片点「一键核验」或此处登记官网后，都会自动变为已启用官方卡，并由 <strong>AI 自动判定探活周期（24h / 7天 / 30天）</strong>免费直连监测更新。
            </span>
          </div>

          {budget && (
            <div className="kb2-budget-bar">
              <div className="kb2-budget-row">
                <strong>Search API 省额度护栏（官网直连探活与公开缓存均 0 消耗）</strong>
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

          {/* 优先展示：从企业文档自动发现的候选官网链接（默认展开，免手动粘贴！） */}
          {!!dashboard?.candidate_urls.length && (
            <div className="wb-panel" style={{ padding: 16, display: "grid", gap: 10 }}>
              <div className="kb2-budget-row">
                <strong>从上传文档自动发现的候选官网链接（{dashboard.candidate_urls.length} 个 · 点击直接免费登记）</strong>
                {selectedCandidateUrls.length > 0 && (
                  <button
                    type="button"
                    className="wb-primary"
                    disabled={!!busyAction}
                    onClick={handleBatchRegisterCandidates}
                  >
                    <Globe size={14} />{busyAction === "batch_official" ? "批量登记中…" : `一键批量登记（${selectedCandidateUrls.length} 个）`}
                  </button>
                )}
              </div>
              <div style={{ display: "grid", gap: 8, maxHeight: 260, overflow: "auto" }}>
                {dashboard.candidate_urls.map(item => {
                  const checked = selectedCandidateUrls.includes(item.url);
                  const isBusy = busyAction === "register:" + item.url;
                  return (
                    <div key={item.url} className="kb2-budget-row" style={{ fontSize: 13, paddingBlock: 4, borderBottom: "1px solid var(--border-hairline)" }}>
                      <label style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, flex: 1, cursor: "pointer" }}>
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={!!busyAction}
                          onChange={e =>
                            setSelectedCandidateUrls(prev =>
                              e.target.checked ? [...prev, item.url] : prev.filter(u => u !== item.url)
                            )
                          }
                        />
                        <span style={{ overflowWrap: "anywhere" }}>
                          <strong>{item.domain}</strong> · {item.url} <small>（{item.section_path || item.file_name}）</small>
                        </span>
                      </label>
                      <button
                        type="button"
                        className="wb-chip"
                        disabled={!!busyAction}
                        onClick={() => void handleRegisterOfficial(item.url, item.section_path, undefined)}
                      >
                        {isBusy ? "登记中…" : "一键登记"}
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* 辅助入口：手动补充官网链接（探活周期默认 AI 自动识别） */}
          <form
            className="kb2-official-form"
            onSubmit={e => {
              e.preventDefault();
              void handleRegisterOfficial(officialUrl, officialHint, officialVol || undefined);
            }}
          >
            <input
              type="url"
              className="wb-field"
              placeholder="手动补充公开 HTTPS 官网链接（选填，0 Search 额度）"
              value={officialUrl}
              disabled={!!busyAction}
              onChange={e => setOfficialUrl(e.target.value)}
            />
            <input
              type="text"
              className="wb-field"
              placeholder="重点关注主题（选填）"
              value={officialHint}
              disabled={!!busyAction}
              onChange={e => setOfficialHint(e.target.value)}
            />
            <select
              className="wb-field"
              value={officialVol}
              disabled={!!busyAction}
              onChange={e => setOfficialVol(e.target.value as "" | KBV2Volatility)}
            >
              <option value="">探活周期：AI 自动识别（推荐）</option>
              <option value="high">手动指定：高易变 · 24h</option>
              <option value="medium">手动指定：中易变 · 7天</option>
              <option value="low">手动指定：低易变 · 30天</option>
            </select>
            <button type="submit" className="wb-primary" disabled={!!busyAction || !officialUrl.trim()}>
              <Globe size={14} />{busyAction.startsWith("register:") ? "抓取中…" : "登记官网"}
            </button>
          </form>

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
              <p className="wb-empty">
                当前尚无已核验生效的官网来源。你可以直接在「知识资产 → 待核验」卡片上点「一键核验」，或在上方候选官网列表里一键登记。
              </p>
            )}
          </div>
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
