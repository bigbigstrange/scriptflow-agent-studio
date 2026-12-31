"use client";

/**
 * 全领域 AI 口播创作主工作台（CreateStudio）
 *
 * 核心流程：
 * - 步骤 1：输入选题，选择个人 IP 身份档案、对标博主风格包与自然流结尾模式（纯自然流 / 轻互动钩子）；
 * - 步骤 2：多选目标叙事架构并并行触发批量口播稿生成（支持联网事实核验与实时进度轮询）；
 * - 步骤 3：成稿在线编辑、对话式一键改稿、批注/直改规则进化、实时红线体检与 Word 导出。
 */

import { useEffect, useRef, useState } from "react";
import {
  ArrowRight, AudioLines, PenLine, ScanLine, SlidersHorizontal, Lightbulb, Check, ChevronDown, Copy, FileText, Flame, Loader2, Pencil, Plus, RotateCcw, Sparkles, UserCircle2, X,
} from "lucide-react";
import {
  ARCHITECTURES, COUNTRIES_AND_SCHOOLS, PRESET_TOPICS, TARGET_AUDIENCES,
  type Architecture, type Country, type HistoryScript, type OfficialFinding, type PresetTopic, type ScriptParagraph,
} from "@/data/preview-data";
import { analyzeScriptRedlines, autoCleanAiStyle, type DynamicRedlineConfig } from "@/lib/redline-checker";
import {
  copyTextToClipboard, createClientId, exportDocxBlob, extractRuleProposal, fetchIpProfiles, pollGenerateBatch, reviseScript,
  startGenerateBatch, retryBatchItem, triggerBlobDownload, type BatchJobResponse,
  type ApiMode, type BatchItemState, type CostUsage, type HotNewsItem, type IndustryPreset, type IPProfile, type RuleExtractionResult, type ScriptAnnotation,
  type StoredScriptRecordPayload, type StylePackMeta, type StyleProfileMeta, type TrafficMode,
} from "@/lib/api-client";
import { rememberSubmission, checkedChoices, retainsNews, retryRequest, updateBatch } from "@/lib/workbench-flow";
import { HotNewsStrip } from "@/components/hot-news-strip";
import { DisassemblyStudioView } from "@/components/disassembly-studio-view";
import { IPProfileModal } from "@/components/ip-profile-modal";
import { RuleProposalModal } from "@/components/rule-proposal-modal";
import { ScriptAnnotationWorkspace } from "@/components/script-annotation-workspace";
import { ScriptDirectEditWorkspace } from "@/components/script-direct-edit-workspace";
import "@/styles/workbench.css";

interface CreateStudioProps {
  accountKey: string;
  resume?: BatchJobResponse | null;
  onCurrentIp: (id: string) => void;
  onProfiles: (names: Record<string, string>) => void;
  canLeave: { current: () => boolean };
  loadedScript?: StoredScriptRecordPayload | null;
  countries?: Country[];
  styleProfiles?: StyleProfileMeta[];
  stylePacks?: StylePackMeta[];
  dynamicRedlineConfig?: DynamicRedlineConfig | null;
  isAdmin?: boolean;
  operatorName?: string;
  apiConnected?: boolean;
  apiMode?: ApiMode;
  activeModel?: string;
  resetSignal?: number;
  requestedStylePack?: { packId: string; serial: number } | null;
  recentScripts?: HistoryScript[];
  onOpenHistoryScript?: (script: HistoryScript) => void;
  onOpenPage?: (page: "knowledge" | "history") => void;
  onStepChange?: (step: number) => void;
  onSaveToHistory?: (script: StoredScriptRecordPayload) => void | Promise<void>;
  onRulesChanged?: () => void | Promise<void>;
  onNotify?: (message: string) => void;
}

interface EditableDoc {
  jobId?: string;
  id: string;
  architectureId: string;
  architectureName: string;
  stylePackId?: string;
  stylePackName?: string;
  formatType?: string;
  title: string;
  body: string;
  originalTitle: string;
  originalBody: string;
  conversationId?: string | null;
  knowledgeSources?: HistoryScript["knowledgeSources"];
  claimWarnings?: HistoryScript["claimWarnings"];
  officialFindings: OfficialFinding[];
  costCny?: number;
  costUsage?: CostUsage;
  modeUsed?: string;
  activeModel?: string;
  saved: boolean;
  syncFailed?: boolean;
}

interface StashedStudioDraft {
  at: number;
  step: number;
  ipProfileId: string;
  topic: string;
  countries: string[];
  schoolIds: string[];
  audience: string[];
  extra: string;
  stylePackId: string;
  styleProfileId: string;
  trafficMode: TrafficMode;
  selectedArchs: string[];
  choiceKey: string;
  activeArchId: string;
  docsByArch: Record<string, EditableDoc>;
  loadedScriptId?: string;
  label: string;
}

const DRAFT_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

function draftStorageKey(accountKey: string): string {
  return "wb.draft.v1/" + accountKey;
}

function readStashedDraft(accountKey: string): StashedStudioDraft | null {
  if (!accountKey || typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(draftStorageKey(accountKey));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StashedStudioDraft;
    if (!parsed || typeof parsed.at !== "number" || Date.now() - parsed.at > DRAFT_MAX_AGE_MS) {
      window.localStorage.removeItem(draftStorageKey(accountKey));
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function writeStashedDraft(accountKey: string, draft: StashedStudioDraft): void {
  if (!accountKey || typeof window === "undefined") return;
  try {
    window.localStorage.setItem(draftStorageKey(accountKey), JSON.stringify(draft));
  } catch {
    // 浏览器隐私模式或配额受限时静默忽略，不阻断编辑与切换
  }
}

function clearStashedDraft(accountKey: string): void {
  if (!accountKey || typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(draftStorageKey(accountKey));
  } catch {
    // ignore
  }
}

function formatDraftTime(ts: number): string {
  try {
    return new Date(ts).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

function formatFindingSummary(raw: string): string {
  const text = (raw || "").trim();
  if (!text) return "";
  const parts: string[] = [];
  for (const line of text.split(/\r?\n/)) {
    let item = line.trim();
    if (!item) continue;
    if (item.startsWith("{")) {
      let extracted = "";
      try {
        const obj = JSON.parse(item) as { summary?: unknown; value?: unknown };
        extracted = String(obj.summary || obj.value || "").trim();
      } catch {
        const mSum = item.match(/"summary"\s*:\s*"([^"]+)/);
        const mVal = item.match(/"value"\s*:\s*"([^"]+)/);
        extracted = (mSum?.[1] || mVal?.[1] || "").trim();
      }
      if (!extracted) continue;
      item = extracted;
    }
    item = item.replace(/^["',}\s]+|["',}\s]+$/g, "");
    if (item && !parts.includes(item)) parts.push(item);
  }
  return parts.join("；") || text;
}

const approaches: Record<string, [string, string]> = {
  multi_entity_comparison: ["横向比较", "把几个选项放在同一把尺子上，讲清各自适合谁。"],
  evolution_blocks: ["讲清来龙去脉", "从变化的起点讲起，串起关键转折和今天的影响。"],
  detective_flashback: ["案例反转", "从意外的结果倒推，找到真正改变结局的细节。"],
  ideal_model_plus_friction: ["算总账", "先算理想收益，再补上容易忽略的成本和限制。"],
  onion_four_layers: ["拆解误区", "从常见看法切入，逐层解释背后的原因和例外。"],
};

const steps = ["输入选题", "选择讲法", "编辑文稿"];
const QUICK_REVISE_PRESETS = [
  { label: "标题压短更抓人", instruction: "把标题严格压到 19 字以内，更抓眼球且和正文要点对齐" },
  { label: "中后段更有活人感", instruction: "让中后段更有面对面聊天的活人感与互动感，干掉平淡说教与说明文腔" },
  { label: "精简压缩啰嗦句", instruction: "删掉重复铺垫和原地复读段落，把整篇收紧到 700-800 字高密度口播" },
  { label: "加强段间衔接", instruction: "优化段落首尾咬合与钩链衔接，让每段自然从上段长出来、读起来一气呵成" },
] as const;

function resolveMicroSteps(item: BatchItemState): Array<{ label: string; state: "pending" | "active" | "done" | "error" }> {
  const stage = item.stage || "";
  if (item.status === "done") {
    return [
      { label: "✓ 01 检索资料", state: "done" },
      { label: "✓ 02 梳理大纲", state: "done" },
      { label: "✓ 03 生成口播稿", state: "done" },
    ];
  }
  if (item.status === "error") {
    return [
      { label: "01 检索资料", state: "done" },
      { label: "02 梳理大纲", state: "done" },
      { label: "! 生成中断", state: "error" },
    ];
  }
  if (/终稿|正文|撰写|润色/.test(stage)) {
    return [
      { label: "✓ 01 检索资料", state: "done" },
      { label: "✓ 02 梳理大纲", state: "done" },
      { label: "● 03 生成口播稿", state: "active" },
    ];
  }
  if (/大纲/.test(stage)) {
    return [
      { label: "✓ 01 检索资料", state: "done" },
      { label: "● 02 梳理大纲", state: "active" },
      { label: "○ 03 生成口播稿", state: "pending" },
    ];
  }
  return [
    { label: "● 01 检索资料", state: "active" },
    { label: "○ 02 梳理大纲", state: "pending" },
    { label: "○ 03 生成口播稿", state: "pending" },
  ];
}

function bodyToParagraphs(body: string): ScriptParagraph[] {
  const chunks = body.split(/\n{2,}/).map(s => s.trim()).filter(Boolean);
  if (!chunks.length) return [{ id: "p1", label: "正文", text: "", locked: false }];
  return chunks.map((text, idx) => ({
    id: `p${idx + 1}`,
    label: idx === 0 ? "开头" : `第${idx + 1}段`,
    text,
    locked: false,
  }));
}

function paragraphsToBody(paragraphs: ScriptParagraph[]): string {
  return paragraphs.map(p => p.text.trim()).filter(Boolean).join("\n\n");
}

function formatDurationClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function formatCny(cny: number): string {
  if (!Number.isFinite(cny) || cny <= 0) return "¥0.00 元";
  return `¥${cny.toFixed(cny < 0.01 ? 4 : 2)} 元`;
}

function formatCostTooltip(usage?: CostUsage): string | undefined {
  if (usage && usage.total_tokens > 0) {
    return `输入 ${usage.input_tokens.toLocaleString()} tokens · 输出含思考 ${(usage.output_tokens + usage.thoughts_tokens).toLocaleString()} tokens · 约 $${usage.cost_usd.toFixed(4)}`;
  }
  return undefined;
}

function mergeCostUsage(prev?: CostUsage, added?: CostUsage): CostUsage | undefined {
  if (!added) return prev;
  if (!prev) return added;
  return {
    ...added,
    input_tokens: prev.input_tokens + added.input_tokens,
    cached_input_tokens: prev.cached_input_tokens + added.cached_input_tokens,
    output_tokens: prev.output_tokens + added.output_tokens,
    thoughts_tokens: prev.thoughts_tokens + added.thoughts_tokens,
    total_tokens: prev.total_tokens + added.total_tokens,
    cost_usd: prev.cost_usd + added.cost_usd,
    cost_cny: Number((prev.cost_cny + added.cost_cny).toFixed(4)),
    call_count: prev.call_count + added.call_count,
  };
}

export function ArchitectureDrawer({ architecture, onClose, onSelect }: {
  architecture: Architecture;
  onClose: () => void;
  onSelect?: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} className="wb-dialog wb-drawer" aria-label={architecture.exampleTitle}
    style={{ margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", borderRadius: 0 }}
    onCancel={onClose} onClick={event => {
      if (event.target !== event.currentTarget) return;
      const box = event.currentTarget.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) onClose();
    }}>
    <header className="wb-recent-head"><span>{architecture.name}</span><button type="button" className="wb-icon-btn" aria-label="关闭示例文章" onClick={onClose}>×</button></header>
    <h2>{architecture.exampleTitle}</h2><p>{architecture.exampleMeta}</p>
    <h3>分段逻辑</h3><ol>{architecture.stages.map(stage => <li key={stage}>{stage}</li>)}</ol>
    <h3>示例文章</h3>{architecture.exampleParagraphs.map((p, i) => <p key={i}>{p}</p>)}
    {onSelect && <button className="wb-primary" onClick={onSelect}>勾选此架构</button>}
  </dialog>;
}

function toggle(ids: string[], id: string) {
  return ids.includes(id) ? ids.filter(value => value !== id) : [...ids, id];
}

function Chips({ label, items, selected, onToggle }: {
  label: string; items: { id: string; name: string }[]; selected: string[]; onToggle: (id: string) => void;
}) {
  return <section><h3>{label}</h3><div className="wb-chips">{items.map(item =>
    <button key={item.id} className="wb-chip" aria-pressed={selected.includes(item.id)} onClick={() => onToggle(item.id)}>{item.name}</button>
  )}</div></section>;
}

function recommend(topic: string, audience: string[], preset?: PresetTopic) {
  if (/对比|比较|怎么选|择校|倒挂/.test(topic)) return "multi_entity_comparison";
  if (/拒录|逆袭|个案|录取|扩招/.test(topic)) return "detective_flashback";
  if (/科研|资助|申博|成绩单|初审/.test(topic) || audience.includes("research")) return "evolution_blocks";
  if (preset) return preset.recommendedArchId;
  if (/费用|预算|回报|回本|工签/.test(topic) || audience.some(id => ["budget", "jobs"].includes(id))) return "ideal_model_plus_friction";
  return "onion_four_layers";
}

export function CreateStudio(props: CreateStudioProps) {
  const { loadedScript, resetSignal } = props;
  const [session, setSession] = useState({ loadedScript, resetSignal, seed: loadedScript, serial: 0 });
  if (session.loadedScript !== loadedScript || session.resetSignal !== resetSignal) {
    const newLoad = loadedScript && (loadedScript.id !== session.loadedScript?.id || loadedScript !== session.loadedScript);
    setSession({ loadedScript, resetSignal, seed: newLoad ? loadedScript : null, serial: session.serial + 1 });
  }
  return <StudioSession key={session.serial} {...props} loadedScript={session.seed} />;
}

const DEFAULT_STYLE_PROFILES: StyleProfileMeta[] = [
  { id: "standard_balanced", name: "标准均衡版", description: "犀利短评与资深顾问笃定语气自然交替", rule_count: 1 },
  { id: "sharp_debunker", name: "犀利拆坑版", description: "戳破误区干脆有锋芒，适合避坑与反常识选题", rule_count: 2 },
  { id: "warm_advisor", name: "温和顾问版", description: "娓娓道来算清账本，适合预算规划与家长决策选题", rule_count: 2 },
];

const FALLBACK_XIAOLIN_STYLE_PACK: StylePackMeta = {
  pack_id: "xiaolin",
  display_name: "小Lin说｜深度知识拆解",
  short_name: "小Lin说",
  tenant_id: "default",
  industry_tags: ["study_abroad"],
  archetype: "solo_deep_knowledge",
  archetype_label: "深度知识拆解",
  format_type: "solo_teleprompter",
  format_label: "单人口播提词器",
  notes: "反常识侦探叙事 + 生活化沙盘，适合 700–850 字高密度深度拆解。",
  is_default: true,
  length_policy: {
    min_chars: 650,
    target_min_chars: 700,
    target_max_chars: 850,
    max_chars: 850,
    max_sentence_chars: 25,
    max_title_chars: 19,
  },
  forbidden_identity_terms: [],
  stripped_risk_patterns: [],
  transition_slots: [],
  architectures: ARCHITECTURES.map(a => ({
    id: a.id,
    name: a.name,
    best_for: a.bestFor,
    preview_summary: a.tagline,
    stages: a.stages,
    example_title: a.exampleTitle,
    example_paragraphs: a.exampleParagraphs,
  })),
};

function toDisplayArchitectures(pack: StylePackMeta): Architecture[] {
  if (pack.is_default || pack.pack_id === "xiaolin") {
    return ARCHITECTURES;
  }
  return pack.architectures.map(a => ({
    id: a.id,
    name: a.name,
    tagline: a.preview_summary || a.best_for,
    bestFor: a.best_for,
    xiaolinRef: pack.display_name,
    stages: a.stages,
    exampleTitle: a.example_title || a.name,
    exampleMeta: `${pack.display_name} · ${pack.archetype_label} · 目标 ${pack.length_policy.target_min_chars}–${pack.length_policy.target_max_chars} 字 · ${pack.format_label}`,
    exampleParagraphs: a.example_paragraphs.length ? a.example_paragraphs : [a.best_for],
  }));
}

const FALLBACK_IP_PROFILES: IPProfile[] = [
  {
    profile_id: "general_creator",
    owner_key: "system",
    is_builtin: true,
    name: "全领域通用（不限行业）",
    industry: "general",
    industry_label: "全领域通用",
    persona_name: "",
    persona_bio: "",
    target_audience: "关注该话题的普通观众",
    business_scope: "",
    tone_notes: "",
    forbidden_terms: [],
    knowledge_notes: "",
    trusted_domains: [],
    default_traffic_mode: "pure_organic",
    created_at: "",
    updated_at: "",
  },
  {
    profile_id: "study_abroad_liying",
    owner_key: "system",
    is_builtin: true,
    name: "李颖博士 · 留学规划",
    industry: "study_abroad",
    industry_label: "留学与国际教育",
    persona_name: "李颖博士",
    persona_bio: "9年高端留学规划经验",
    target_audience: "留学申请学生及家长",
    business_scope: "英港新澳美欧高端留学规划",
    tone_notes: "",
    forbidden_terms: [],
    knowledge_notes: "",
    trusted_domains: [],
    default_traffic_mode: "pure_organic",
    created_at: "",
    updated_at: "",
  },
];

const FALLBACK_INDUSTRIES: IndustryPreset[] = [
  {
    id: "general",
    label: "全领域通用",
    default_audience: "关注该话题的普通观众",
    placeholder: "输入任意领域选题，例如：今年买新能源车值不值得？20万预算怎么选不踩坑",
    sample_topics: [
      "今年买新能源车值不值得？20万预算怎么选不踩坑",
      "35岁职场转型，先裸辞还是先攒退路？",
      "普通家庭买房，总价和地段到底怎么权衡？",
    ],
  },
  {
    id: "study_abroad",
    label: "留学与国际教育",
    default_audience: "留学申请学生及家长",
    placeholder: "输入留学选题，例如：英国商业预科值不值得读？双非均分80怎么直申QS前100",
    sample_topics: PRESET_TOPICS.slice(0, 3).map(p => p.title),
  },
];

function StudioSession({
  accountKey, resume, onCurrentIp, onProfiles, canLeave, resetSignal, loadedScript, requestedStylePack, onSaveToHistory, onRulesChanged, onNotify, recentScripts = [], onOpenHistoryScript, onOpenPage, onStepChange,
  countries: catalog = COUNTRIES_AND_SCHOOLS, styleProfiles = DEFAULT_STYLE_PROFILES, stylePacks = [],
  dynamicRedlineConfig, isAdmin = false, operatorName = "", apiConnected, apiMode = "auto",
}: CreateStudioProps) {
  const availableStylePacks = stylePacks.length ? stylePacks : [FALLBACK_XIAOLIN_STYLE_PACK];
  const restored = resume?.parameters;
  const initialPackId = restored?.style_pack_id || loadedScript?.stylePackId || "xiaolin";
  const initialPreset = PRESET_TOPICS.find(p => p.id === loadedScript?.id || p.title === loadedScript?.title);
  const [step, setStep] = useState(loadedScript || restored ? 2 : 0);
  const [homeMode, setHomeMode] = useState<"write" | "disassemble">("write");
  const [ipProfiles, setIpProfiles] = useState<IPProfile[]>(FALLBACK_IP_PROFILES);
  const [industryPresets, setIndustryPresets] = useState<IndustryPreset[]>(FALLBACK_INDUSTRIES);
  const identityKey = "wb.ip/" + accountKey;
  const [ipProfileId, setIpProfileId] = useState(() => {
    if (restored?.ip_profile_id) return restored.ip_profile_id;
    if (loadedScript) return loadedScript.ipProfileId || "general_creator";
    try {
      return (accountKey && localStorage.getItem(identityKey)) || "general_creator";
    } catch { return "general_creator"; }
  });
  const [confirmedIp, setConfirmedIp] = useState("");
  const [legacyIp, setLegacyIp] = useState("");
  const pendingSubmit = useRef<{ body: string; token: string } | null>(null);
  const sending = useRef(false);
  const originalJob = useRef(resume?.job_id);
  const [pollPaused, setPollPaused] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [showMore, setShowMore] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [previewConversation, setPreviewConversation] = useState<string | null>();
  const [preview, setPreview] = useState(false);
  const choiceKey = useRef(restored ? JSON.stringify([restored.topic.trim(), initialPackId]) : "");
  const [ipModalOpen, setIpModalOpen] = useState(false);
  const [editingIp, setEditingIp] = useState<IPProfile | null>(null);
  const [topic, setTopic] = useState(restored?.topic || loadedScript?.topic || loadedScript?.title || "");
  const [countries, setCountries] = useState<string[]>(restored?.target_countries ?? loadedScript?.countries ?? (loadedScript ? [loadedScript.country].filter(Boolean) : []));
  const [schoolIds, setSchools] = useState<string[]>(restored?.target_schools ?? loadedScript?.schools ?? initialPreset?.defaultSchools ?? []);
  const [audience, setAudience] = useState<string[]>(initialPreset?.defaultAudienceIds || []);
  const [extra, setExtra] = useState(restored?.target_audience || loadedScript?.audience || "");
  const [stylePackId, setStylePackId] = useState<string>(initialPackId);
  const [styleProfileId, setStyleProfileId] = useState<string>(restored?.style_profile_id || "standard_balanced");
  const [trafficMode, setTrafficMode] = useState<TrafficMode>(restored?.traffic_mode || "pure_organic");
  const trafficChosen = useRef(!!restored);
  const [selectedHotNews, setSelectedHotNews] = useState<HotNewsItem | null>(null);
  const [filter, setFilter] = useState<"country" | "school" | "audience" | "style" | "pack" | "traffic" | null>(null);
  const [customAudienceOpen, setCustomAudienceOpen] = useState(false);

  const validIp = ipProfiles.some(p => p.profile_id === ipProfileId);
  const activeIpProfile = ipProfiles.find(p => p.profile_id === ipProfileId) || ipProfiles[0] || FALLBACK_IP_PROFILES[0];
  const isStudyAbroad = activeIpProfile.industry === "study_abroad";
  const activeIndustryPreset = industryPresets.find(i => i.id === activeIpProfile.industry) || industryPresets[0] || FALLBACK_INDUSTRIES[0];

  useEffect(() => {
    let active = true;
    fetchIpProfiles()
      .then(res => {
        if (!active) return;
        if (res.profiles?.length) {
          setIpProfiles(res.profiles.filter(ip => ip.can_use !== false));
          const mode = res.profiles.find(ip => ip.profile_id === ipProfileId)?.default_traffic_mode;
          if (mode && !trafficChosen.current) setTrafficMode(mode);
        }
        if (res.industries?.length) setIndustryPresets(res.industries);
      })
      .catch(() => {
        // Fallback to built-ins when offline
      });
    return () => { active = false; };
  }, [operatorName]);

  useEffect(() => {
    onProfiles(Object.fromEntries(ipProfiles.map(ip => [ip.profile_id, ip.name])));
  }, [ipProfiles, onProfiles]);

  function handleSelectIpProfile(nextId: string, saved?: IPProfile) {
    trafficChosen.current = true;
    setIpProfileId(nextId);
    try { if (accountKey) localStorage.setItem(identityKey, nextId); } catch { /* 禁用存储时仅本次有效 */ }
    setUndoTopic(null);
    setAudience([]);
    setExtra("");
    setFilter(null);
    const found = saved ?? ipProfiles.find(p => p.profile_id === nextId);
    if (found?.default_traffic_mode) {
      setTrafficMode(found.default_traffic_mode);
    }
    if (found && found.industry !== "study_abroad") {
      setCountries([]);
      setSchools([]);
      if (filter === "country" || filter === "school") setFilter(null);
    }
  }

  // 响应从「博主拆解工坊」点击「去写稿 / 立即写稿」传入的目标风格包，自动预选该风格包及其首套架构
  const lastRequestedPackSerial = useRef(0);
  useEffect(() => {
    if (!requestedStylePack || requestedStylePack.serial === lastRequestedPackSerial.current) return;
    lastRequestedPackSerial.current = requestedStylePack.serial;
    const matched = availableStylePacks.find(p => p.pack_id === requestedStylePack.packId);
    if (matched) {
      choiceKey.current = "";
      setStylePackId(matched.pack_id);
      if (matched.is_default || matched.pack_id === "xiaolin") {
        setSelectedArchs([ARCHITECTURES[0].id]);
      } else if (matched.architectures[0]?.id) {
        setSelectedArchs([matched.architectures[0].id]);
      }
      setHomeMode("write");
      setStep(0);
      setFilter(null);
      onNotify?.(`已切换风格：${matched.short_name || matched.display_name}`);
    }
  }, [requestedStylePack, availableStylePacks, onNotify]);

  const activeStylePack = availableStylePacks.find(p => p.pack_id === stylePackId) || availableStylePacks[0];
  const packArchitectures = toDisplayArchitectures(activeStylePack);

  // V2.2 双模式规则进化状态（方式 A：Word 批注；方式 B：并排直改）
  const [ruleWorkspaceMode, setRuleWorkspaceMode] = useState<"normal" | "annotations" | "direct_edit">("normal");
  const [annotationsByArch, setAnnotationsByArch] = useState<Record<string, ScriptAnnotation[]>>({});
  const [directEditTitle, setDirectEditTitle] = useState("");
  const [directEditBody, setDirectEditBody] = useState("");
  const [directEditNote, setDirectEditNote] = useState("");
  const [extractingRule, setExtractingRule] = useState(false);
  const [activeExtraction, setActiveExtraction] = useState<RuleExtractionResult | null>(null);

  const [selectedArchs, setSelectedArchs] = useState<string[]>(() =>
    restored?.architecture_ids ?? (loadedScript?.architectureId ? [loadedScript.architectureId] : [ARCHITECTURES[0].id])
  );
  const [drawer, setDrawer] = useState<Architecture | null>(null);

  // Batch generation & multi-script docs
  const [batchItems, setBatchItems] = useState<BatchItemState[]>(resume?.items ?? []);
  const [docsByArch, setDocsByArch] = useState<Record<string, EditableDoc>>(() => {
    if (!loadedScript) return {};
    const bodyText = paragraphsToBody(loadedScript.paragraphs);
    const archId = loadedScript.architectureId || ARCHITECTURES[0].id;
    const loadedPack = availableStylePacks.find(p => p.pack_id === (loadedScript.stylePackId || "xiaolin"));
    const archName = loadedPack?.architectures.find(a => a.id === archId)?.name
      || ARCHITECTURES.find(a => a.id === archId)?.name || archId;
    return {
      [archId]: {
        id: loadedScript.id,
        architectureId: archId,
        architectureName: archName,
        stylePackId: loadedScript.stylePackId || "xiaolin",
        stylePackName: loadedScript.stylePackName || loadedPack?.display_name || "小Lin说｜深度知识拆解",
        formatType: loadedPack?.format_type || "solo_teleprompter",
        title: loadedScript.title,
        body: bodyText,
        originalTitle: loadedScript.title,
        originalBody: bodyText,
        knowledgeSources: loadedScript.knowledgeSources,
        claimWarnings: loadedScript.claimWarnings,
        officialFindings: loadedScript.officialFindings || [],
        modeUsed: loadedScript.modeUsed,
        costCny: loadedScript.costCny ?? undefined,
        saved: true,
      },
    };
  });
  const [activeArchId, setActiveArchId] = useState<string>(() =>
    restored?.architecture_ids[0] || loadedScript?.architectureId || ARCHITECTURES[0].id
  );
  const [jobId, setJobId] = useState<string | null>(resume?.job_id ?? null);
  const [reviseOpen, setReviseOpen] = useState(false);
  const [reviseInput, setReviseInput] = useState("");
  const [revising, setRevising] = useState(false);

  const [exporting, setExporting] = useState(false);
  const [savingId, setSavingId] = useState("");
  const [undoTopic, setUndoTopic] = useState<ReturnType<typeof currentTopic> | null>(null);
  function currentTopic() {
    return { topic, countries, schoolIds, audience, extra, selectedHotNews };
  }
  function restoreTopic(value: ReturnType<typeof currentTopic>) {
    setTopic(value.topic);
    setCountries(value.countries);
    setSchools(value.schoolIds);
    setAudience(value.audience);
    setExtra(value.extra);
    setSelectedHotNews(value.selectedHotNews);
    setUndoTopic(null);
  }
  const titleInput = useRef<HTMLTextAreaElement>(null);
  const bodyInput = useRef<HTMLTextAreaElement>(null);
  function locateMatch(value: string) {
    const input = [bodyInput.current, titleInput.current].find(field => field?.value.includes(value));
    if (!input) return;
    const start = input.value.indexOf(value);
    input.focus();
    input.setSelectionRange(start, start + value.length);
    input.scrollIntoView({ block: "center" });
  }
  const topicInput = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const main = document.querySelector(".wb-main");
    if (main) main.scrollTop = 0;
    else window.scrollTo({ top: 0 });
  }, [step]);

  useEffect(() => { onStepChange?.(step); }, [step, onStepChange]);

  const [stashedDraft, setStashedDraft] = useState<StashedStudioDraft | null>(() => readStashedDraft(accountKey));
  const [usingStashBannerHidden, setUsingStashBannerHidden] = useState(false);

  // 刷新或再次点回同一历史文稿时自动恢复暂存草稿（按 accountKey 严格隔离）
  useEffect(() => {
    if (!accountKey || restored || requestedStylePack) return;
    const savedDraft = readStashedDraft(accountKey);
    if (!savedDraft) return;
    // 情况 1：刚点开的历史文稿正好有未保存的暂存修改 → 直接恢复继续编辑
    if (loadedScript && savedDraft.loadedScriptId === loadedScript.id && Object.keys(savedDraft.docsByArch || {}).length > 0) {
      setDocsByArch(savedDraft.docsByArch);
      if (savedDraft.activeArchId) setActiveArchId(savedDraft.activeArchId);
      setStep(2);
      setUsingStashBannerHidden(true);
      onNotify?.("已自动恢复该文稿的暂存修改");
      return;
    }
    // 情况 2：首次加载/刷新页面（非主动点“新建口播文稿”）→ 自动恢复上次暂存草稿
    if (!loadedScript && !resetSignal) {
      setIpProfileId(savedDraft.ipProfileId || "general_creator");
      setTopic(savedDraft.topic || "");
      setCountries(savedDraft.countries || []);
      setSchools(savedDraft.schoolIds || []);
      setAudience(savedDraft.audience || []);
      setExtra(savedDraft.extra || "");
      if (savedDraft.stylePackId) setStylePackId(savedDraft.stylePackId);
      if (savedDraft.styleProfileId) setStyleProfileId(savedDraft.styleProfileId);
      if (savedDraft.trafficMode) {
        trafficChosen.current = true;
        setTrafficMode(savedDraft.trafficMode);
      }
      if (savedDraft.selectedArchs?.length) setSelectedArchs(savedDraft.selectedArchs);
      choiceKey.current = savedDraft.choiceKey || "";
      if (savedDraft.docsByArch && Object.keys(savedDraft.docsByArch).length > 0) {
        setDocsByArch(savedDraft.docsByArch);
        setActiveArchId(savedDraft.activeArchId || Object.keys(savedDraft.docsByArch)[0]);
      }
      setStep(savedDraft.step ?? 0);
      setUsingStashBannerHidden(true);
      onNotify?.(`已自动恢复上次暂存草稿：${savedDraft.label}`);
    }
  }, []);

  function buildCurrentDraft(): StashedStudioDraft | null {
    const unsavedDocs = Object.values(docsByArch).some(doc => !doc.saved);
    const hasTopicDraft = step < 2 && Boolean(topic.trim());
    if (!unsavedDocs && !hasTopicDraft) return null;
    const currentDoc = docsByArch[activeArchId];
    const label = (currentDoc?.title || topic.trim() || "未命名草稿").slice(0, 32);
    return {
      at: Date.now(),
      step,
      ipProfileId,
      topic,
      countries,
      schoolIds,
      audience,
      extra,
      stylePackId,
      styleProfileId,
      trafficMode,
      selectedArchs,
      choiceKey: choiceKey.current,
      activeArchId,
      docsByArch,
      loadedScriptId: loadedScript?.id,
      label,
    };
  }

  function stashCurrentDraftNow(): boolean {
    const payload = buildCurrentDraft();
    if (!payload) return false;
    writeStashedDraft(accountKey, payload);
    setStashedDraft(payload);
    return true;
  }

  function applyStashedDraft() {
    const target = readStashedDraft(accountKey) || stashedDraft;
    if (!target) return;
    setHomeMode("write");
    setIpProfileId(target.ipProfileId || "general_creator");
    setTopic(target.topic || "");
    setCountries(target.countries || []);
    setSchools(target.schoolIds || []);
    setAudience(target.audience || []);
    setExtra(target.extra || "");
    if (target.stylePackId) setStylePackId(target.stylePackId);
    if (target.styleProfileId) setStyleProfileId(target.styleProfileId);
    if (target.trafficMode) {
      trafficChosen.current = true;
      setTrafficMode(target.trafficMode);
    }
    if (target.selectedArchs?.length) setSelectedArchs(target.selectedArchs);
    choiceKey.current = target.choiceKey || "";
    if (target.docsByArch && Object.keys(target.docsByArch).length > 0) {
      setDocsByArch(target.docsByArch);
      setActiveArchId(target.activeArchId || Object.keys(target.docsByArch)[0]);
    } else {
      setDocsByArch({});
    }
    setStep(target.step ?? 0);
    setUsingStashBannerHidden(true);
    onNotify?.(`已恢复暂存草稿：${target.label}`);
  }

  function discardStashedDraft() {
    clearStashedDraft(accountKey);
    setStashedDraft(null);
    setUsingStashBannerHidden(true);
    onNotify?.("已清空暂存草稿");
  }

  // 防抖自动暂存：编辑标题/正文或输入选题时每 400ms 自动落盘到本账号草稿槽，刷新或切走绝不丢失
  useEffect(() => {
    if (!accountKey) return;
    const timer = window.setTimeout(() => {
      const payload = buildCurrentDraft();
      if (payload) {
        writeStashedDraft(accountKey, payload);
        setStashedDraft(payload);
        setUsingStashBannerHidden(true);
      }
    }, 400);
    return () => window.clearTimeout(timer);
  }, [accountKey, step, ipProfileId, topic, countries, schoolIds, audience, extra, stylePackId, styleProfileId, trafficMode, selectedArchs, activeArchId, docsByArch, loadedScript?.id]);

  useEffect(() => {
    function rememberDraftOnHide() {
      stashCurrentDraftNow();
    }
    window.addEventListener("pagehide", rememberDraftOnHide);
    return () => window.removeEventListener("pagehide", rememberDraftOnHide);
  });

  // Poll batch generation progress until all architectures finish
  useEffect(() => {
    if (!jobId || pollPaused) return;
    let failures = 0;
    let active = true;
    let timer: number;

    async function poll() {
      try {
        const job = await pollGenerateBatch(jobId!);
        if (!active) return;
        failures = 0;
        setBatchItems(previous => updateBatch(previous, job.items));
        setDocsByArch(prev => {
          const next = { ...prev };
          for (const item of job.items) {
            if (item.status === "done" && item.script && !next[item.architecture_id]) {
              next[item.architecture_id] = {
                id: createClientId(),
                jobId: job.job_id,
                architectureId: item.script.architecture_id,
                architectureName: item.script.architecture_name,
                stylePackId: item.script.style_pack_id || job.style_pack_id || stylePackId,
                stylePackName: item.script.style_pack_name || job.style_pack_name || activeStylePack.display_name,
                formatType: item.script.format_type || job.format_type || activeStylePack.format_type,
                title: item.script.title,
                body: item.script.body,
                originalTitle: item.script.title,
                originalBody: item.script.body,
                conversationId: item.script.conversation_id,
                knowledgeSources: item.script.knowledge_sources,
                claimWarnings: item.script.claim_warnings,
                officialFindings: item.script.official_findings || [],
                modeUsed: item.script.mode_used,
                costCny: item.script.cost_usage?.cost_cny,
                costUsage: item.script.cost_usage,
                activeModel: item.script.active_model || job.active_model,
                saved: false,
              };
            }
          }
          return next;
        });
        // Auto-focus the first completed script if current active tab isn't ready yet
        setActiveArchId(curr => {
          const currItem = job.items.find(i => i.architecture_id === curr);
          if (!currItem || currItem.status === "done") return curr;
          const firstDone = job.items.find(i => i.status === "done");
          return firstDone ? firstDone.architecture_id : curr;
        });

        if (job.status === "running") {
          timer = window.setTimeout(poll, 2000);
        } else {
          setJobId(null);
          const doneCount = job.items.filter(i => i.status === "done").length;
          const errCount = job.items.filter(i => i.status === "error").length;
          const totalCost = job.total_cost_cny ?? 0;
          if (doneCount > 0 && errCount === 0) {
            onNotify?.(`已完成 ${doneCount} 篇口播稿生成` + (totalCost > 0 ? `，本次共花费 ${formatCny(totalCost)}` : ""));
          } else if (doneCount > 0 && errCount > 0) {
            onNotify?.(`已完成 ${doneCount} 篇，${errCount} 篇失败` + (totalCost > 0 ? `（已生成部分花费 ${formatCny(totalCost)}）` : ""));
          } else {
            onNotify?.("生成失败，请检查错误信息后重试");
          }
        }
      } catch (err) {
        if (!active) return;
        if (++failures >= 3) {
          setPollPaused(true);
          onNotify?.(err instanceof Error ? err.message : "查询生成进度失败");
        } else timer = window.setTimeout(poll, 3000 * failures);
      }
    }

    timer = window.setTimeout(poll, resume ? 0 : 700);
    return () => { active = false; window.clearTimeout(timer); };
  }, [jobId, pollPaused, onNotify]);

  const selectedCountries = catalog.filter(country => countries.includes(country.id));
  const countryLabel = selectedCountries.map(country => country.name).join("、");
  const availableSchools = selectedCountries.flatMap(country => country.schools);
  const preset = PRESET_TOPICS.find(p => p.title === topic.trim()) ?? (topic === loadedScript?.title ? initialPreset : undefined);
  const selectedSchools = availableSchools.filter(s => schoolIds.includes(s.id));
  const readership = isStudyAbroad
    ? ([extra.trim(), ...TARGET_AUDIENCES.filter(a => audience.includes(a.id)).map(a => a.name)].filter(Boolean).join("、") || activeIpProfile.target_audience || "留学申请学生及家长")
    : (extra.trim() || activeIpProfile.target_audience || "关注该话题的普通观众");
  const recommended = selectedHotNews?.recommended_architecture || recommend(topic + " " + extra, audience, preset);
  const ranked = [...packArchitectures].sort((a, b) => Number(b.id === recommended) - Number(a.id === recommended));
  const recommendedArchId = ranked[0]?.id;
  const keyFor = (pack: string) => JSON.stringify([topic.trim(), pack]);
  const chosen = checkedChoices(selectedArchs, ranked);
  const visibleChoices = ranked.filter((a, i) => showMore || i < 3 || chosen.includes(a.id));
  const policy = activeStylePack.length_policy;

  function handleSelectStylePack(nextPackId: string) {
    if (nextPackId !== activeStylePack.pack_id) {
      const pack = availableStylePacks.find(p => p.pack_id === nextPackId);
      if (!pack) return;
      const options = toDisplayArchitectures(pack);
      const first = options.find(a => a.id === recommended) || options[0];
      setStylePackId(nextPackId);
      setSelectedArchs(first ? [first.id] : []);
      choiceKey.current = keyFor(nextPackId);
      setShowMore(false);
      if (step === 1) onNotify?.("风格已切换，请确认新的讲法");
    }
    setFilter(null);
  }

  function goToArchStep() {
    if (!topic.trim() || !validIp) return;
    const key = keyFor(activeStylePack.pack_id);
    if (key !== choiceKey.current) {
      setSelectedArchs(recommendedArchId ? [recommendedArchId] : []);
      choiceKey.current = key;
      setShowMore(false);
    }
    setStep(1);
  }

  function replaceTopic(next: string, news: HotNewsItem | null = null) {
    setUndoTopic(currentTopic());
    setTopic(next);
    setSelectedHotNews(news);
    setFilter(null);
    setCustomAudienceOpen(false);
    topicInput.current?.focus();
  }

  function selectPreset(p: PresetTopic) {
    replaceTopic(p.title);
    setCountries(p.defaultCountries);
    setSchools(p.defaultSchools);
    setAudience(p.defaultAudienceIds);
    setExtra("");

  }

  function selectHotNews(item: HotNewsItem) {
    replaceTopic(item.suggested_topic, item);
    if (isStudyAbroad) {
      setCountries(item.target_countries.filter(code => catalog.some(c => c.id === code)));
      setSchools([]);
    }
  }

  const lastRequest = useRef<Parameters<typeof startGenerateBatch>[0] | null>(restored ?? null);

  async function startBatchGeneration(retryId?: string) {
    if ((retryId && !lastRequest.current) || submitting || jobId || (!retryId && (!validIp || !topic.trim()))) return;
    const request = retryId && lastRequest.current
      ? retryRequest(lastRequest.current, batchItems, retryId, apiMode)
      : {
        topic: topic.trim(),
        target_countries: isStudyAbroad ? countries : [],
        target_schools: isStudyAbroad ? schoolIds : [],
        target_audience: readership,
        architecture_ids: chosen,
        style_profile_id: isStudyAbroad && activeStylePack.is_default ? styleProfileId : null,
        style_pack_id: activeStylePack.pack_id,
        traffic_mode: trafficMode,
        ip_profile_id: activeIpProfile.profile_id,
        mode: apiMode,
        hot_news_context: selectedHotNews ? {
          news_id: selectedHotNews.id,
          platform: selectedHotNews.platform,
          platform_label: selectedHotNews.platform_label,
          category: selectedHotNews.category,
          date: selectedHotNews.date,
          headline: selectedHotNews.headline,
          source: selectedHotNews.source,
          summary: selectedHotNews.summary,
          bridge_angle: selectedHotNews.bridge_angle,
        } : null,
      };
    if (!request) {
      onNotify?.("重试须使用原写作模式，请先确认当前模式");
      return;
    }
    const ids = request.architecture_ids;
    if (!ids.length) return;
    if (!retryId && hasEdits && !window.confirm("重新生成会替换当前批次，未保存的修改将丢失。继续吗？")) return;
    if (!apiConnected) {
      if (retryId || apiMode !== "mock") {
        onNotify?.("连接中断，请恢复后重试");
        return;
      }
      setActiveArchId(ids[0]);
      const localDocs: Record<string, EditableDoc> = {};
      const localItems: BatchItemState[] = ids.map(aid => {
        const arch = packArchitectures.find(a => a.id === aid) || packArchitectures[0];
        const sampleBody = preset && activeStylePack.is_default
          ? paragraphsToBody(preset.paragraphs)
          : trafficMode === "organic_soft_hook"
            ? `${topic.trim()}，很多同学和家长第一反应都容易走偏。\n\n今天按「${activeStylePack.short_name} · ${arch.name}」的思路帮你把这笔账算清楚。\n\n如果有具体拿不准的地方，可以评论区聊聊或者私信问我。`
            : `${topic.trim()}，很多同学和家长第一反应都容易走偏。\n\n今天按「${activeStylePack.short_name} · ${arch.name}」的思路帮你把这笔账算清楚。\n\n前期把规则核对透，少一点想当然的假设，结果自然稳很多。`;
        localDocs[aid] = {
          id: createClientId(),
          architectureId: aid,
          architectureName: arch.name,
          stylePackId: activeStylePack.pack_id,
          stylePackName: activeStylePack.display_name,
          formatType: activeStylePack.format_type,
          title: topic.trim(),
          body: sampleBody,
          originalTitle: topic.trim(),
          originalBody: sampleBody,
          officialFindings: preset?.officialFindings || [],
          modeUsed: "mock",
          activeModel: "本地演示模式",
          saved: false,
        };
        return {
          architecture_id: aid,
          architecture_name: arch.name,
          status: "done",
          stage: "已完成（本地演示）",
          elapsed_seconds: 0.2,
        };
      });
      lastRequest.current = request;
      setAnnotationsByArch({});
      setReviseOpen(false);
      setRuleWorkspaceMode("normal");
      setBatchItems(localItems);
      setDocsByArch(localDocs);
      setStep(2);
      return;
    }

    if (sending.current) return;
    const retryItem = batchItems.find(item => item.architecture_id === retryId);
    if (retryId && (!retryItem || !originalJob.current)) return;
    if (retryItem && (retryItem.interrupted || request.mode !== "mock") && !window.confirm(
      request.mode === "mock" ? "仅重试中断的模拟稿件《" + retryItem.architecture_name + "》？" :
      "仅重试《" + retryItem.architecture_name + "》。上次请求可能已计费，本次将重新调用模型，其他稿件不变。"
    )) return;
    const body = JSON.stringify(request);
    sending.current = true;
    setSubmitting(true);
    try {
      let job: BatchJobResponse;
      if (retryItem && originalJob.current) {
        job = await retryBatchItem(originalJob.current, retryItem);
      } else {
        if (pendingSubmit.current?.body !== body) pendingSubmit.current = { body, token: createClientId() };
        let ticket;
        if (accountKey) {
          try { ticket = await rememberSubmission(accountKey, body, pendingSubmit.current.token, sessionStorage); }
          catch { /* 不支持会话存储时，保留当前页面的提交编号 */ }
        }
        job = await startGenerateBatch({ ...request, request_id: ticket?.token ?? pendingSubmit.current.token });
        ticket?.acknowledge();
        pendingSubmit.current = null;
      }
      originalJob.current = job.job_id;
      if (retryId) {
        setBatchItems(prev => updateBatch(prev, job.items));
      } else {
        lastRequest.current = request;
        setDocsByArch({});
        setBatchItems(job.items);
        setAnnotationsByArch({});
        setReviseOpen(false);
        setReviseInput("");
        setRuleWorkspaceMode("normal");
      }
      setActiveArchId(ids[0]);
      setStep(2);
      setJobId(job.job_id);
    } catch (error) {
      onNotify?.(error instanceof Error ? error.message : "启动生成任务失败");
    } finally {
      sending.current = false;
      setSubmitting(false);
    }
  }

  const activeDoc = docsByArch[activeArchId];
  const source = lastRequest.current;
  const docTopic = source?.topic ?? loadedScript?.topic ?? loadedScript?.title ?? "";
  const docCountries = source?.target_countries ?? loadedScript?.countries ?? [];
  const docSchools = source?.target_schools ?? loadedScript?.schools ?? [];
  const docAudience = source?.target_audience ?? loadedScript?.audience ?? "";
  const docIpId = source?.ip_profile_id || loadedScript?.ipProfileId || legacyIp;
  const docIp = ipProfiles.find(ip => ip.profile_id === docIpId);
  const rulesIp = step === 2 && docIpId ? docIpId : ipProfileId;
  useEffect(() => { onCurrentIp(rulesIp); }, [rulesIp, onCurrentIp]);
  const saving = Boolean(savingId);
  const busy = submitting || Boolean(jobId) || saving || revising || extractingRule;
  const comparing = ruleWorkspaceMode === "direct_edit";
  const hasEdits = Object.values(docsByArch).some(doc => !doc.saved) || (comparing &&
    (directEditTitle !== activeDoc?.title || directEditBody !== activeDoc?.body));
  useEffect(() => {
    canLeave.current = () => {
      if (busy) {
        onNotify?.("请等待当前任务完成");
        return false;
      }
      if (stashCurrentDraftNow()) {
        onNotify?.("已自动暂存当前草稿，随时可返回继续编辑");
      }
      return true;
    };
    if (!busy) return;
    function warn(event: BeforeUnloadEvent) { event.preventDefault(); event.returnValue = true; }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  });

  const activeDocPack = availableStylePacks.find(p => p.pack_id === (activeDoc?.stylePackId || activeStylePack.pack_id)) || activeStylePack;
  const effectiveRedlineConfig: DynamicRedlineConfig | null = {
    ...(dynamicRedlineConfig ?? {}),
    traffic_mode: source?.traffic_mode ?? "pure_organic",
    style_pack: {
      pack_id: activeDocPack.pack_id,
      display_name: activeDocPack.display_name,
      format_type: activeDocPack.format_type,
      is_default: activeDocPack.is_default,
      length_policy: activeDocPack.length_policy,
      forbidden_identity_terms: activeDocPack.forbidden_identity_terms,
      transition_slots: activeDocPack.transition_slots,
    },
  };
  const activeBatchItem = batchItems.find(item => item.architecture_id === activeArchId);
  const anyRunning = batchItems.some(item => item.status === "queued" || item.status === "running");
  const sources = activeDoc?.knowledgeSources?.filter(row => activeDoc.body.includes(row.sentence)) ?? [];
  const claimWarnings = activeDoc?.claimWarnings?.filter(row => !row.sentence || activeDoc.body.includes(row.sentence)) ?? [];
  const report = activeDoc ? analyzeScriptRedlines(activeDoc.body, activeDoc.title, effectiveRedlineConfig) : null;
  const hardSafetyItems = report ? report.items.filter(item => item.status === "veto") : [];
  const availableStyles = styleProfiles.length ? styleProfiles : DEFAULT_STYLE_PROFILES;
  const activeStyleMeta = availableStyles.find(s => s.id === styleProfileId) || availableStyles[0];
  const maxTitleLimit = activeDocPack.is_default
    ? ((dynamicRedlineConfig?.numeric_limits?.max_title_chars_exclusive ?? 20) - 1)
    : activeDocPack.length_policy.max_title_chars;
  const activeAnnotations = annotationsByArch[activeArchId] || [];

  function openAnnotationsMode() {
    setReviseOpen(false);
    setRuleWorkspaceMode(prev => prev === "annotations" ? "normal" : "annotations");
  }

  function openDirectEditMode() {
    if (!activeDoc) return;
    setReviseOpen(false);
    if (ruleWorkspaceMode === "direct_edit") {
      setRuleWorkspaceMode("normal");
      return;
    }
    setPreview(false);
    setDirectEditTitle(activeDoc.title);
    setDirectEditBody(activeDoc.body);
    setDirectEditNote("");
    setRuleWorkspaceMode("direct_edit");
  }

  async function handleExtractFromMode(modeType: "annotations" | "direct_edit") {
    if (!activeDoc || extractingRule) return;
    if (!apiConnected) {
      onNotify?.("本地离线演示模式下暂不支持连接规则抽象引擎，请先启动后端服务。");
      return;
    }
    setExtractingRule(true);
    try {
      const result = await extractRuleProposal({
        script_id: loadedScript?.id === activeDoc.id ? activeDoc.id : undefined,
        job_id: activeDoc.jobId,
        ip_profile_id: docIpId || undefined,
        source_mode: modeType,
        topic: docTopic || activeDoc.title,
        original_title: activeDoc.title,
        original_body: activeDoc.body,
        annotations: modeType === "annotations" ? activeAnnotations : [],
        revised_title: modeType === "direct_edit" ? directEditTitle : "",
        revised_body: modeType === "direct_edit" ? directEditBody : "",
        user_note: modeType === "direct_edit" ? directEditNote.trim() : "",
        architecture_id: activeDoc.architectureId,
        style_profile_id: source?.style_profile_id || "standard_balanced",
        style_pack_id: activeDocPack.pack_id,
        mode: apiMode,
      });
      setActiveExtraction(result);
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : "规则抽象失败，请重试");
    } finally {
      setExtractingRule(false);
    }
  }

  function updateActiveDoc(patch: Partial<EditableDoc>) {
    setDocsByArch(prev => {
      const current = prev[activeArchId];
      if (!current) return prev;
      return { ...prev, [activeArchId]: { ...current, ...patch } };
    });
  }

  function showRevision(title: string, body: string) {
    setDirectEditTitle(title);
    setDirectEditBody(body);
    setDirectEditNote("");
    setPreview(true);
    setReviseOpen(false);
    setReviseInput("");
    setRuleWorkspaceMode("direct_edit");
  }

  async function handleRevise(customInstruction?: string) {
    const instruction = (customInstruction ?? reviseInput).trim();
    if (!activeDoc || !instruction || revising || !docIp) return;
    setRevising(true);
    try {
      if (!apiConnected) {
        onNotify?.("连接中断，暂时无法改写");
        return;
      }
      const res = await reviseScript({
        script_id: loadedScript?.id === activeDoc.id ? activeDoc.id : undefined,
        job_id: activeDoc.jobId,
        title: activeDoc.title,
        body: activeDoc.body,
        instruction,
        architecture_id: activeDoc.architectureId,
        style_profile_id: source?.style_profile_id ?? null,
        style_pack_id: activeDocPack.pack_id,
        ip_profile_id: docIp.profile_id,
        conversation_id: activeDoc.conversationId,
        mode: apiMode,
      });
      showRevision(res.title, res.body);
      setPreviewConversation(res.conversation_id);
      updateActiveDoc({
        costCny: res.cost_usage
          ? Number(((activeDoc.costCny ?? 0) + res.cost_usage.cost_cny).toFixed(4))
          : activeDoc.costCny,
        costUsage: mergeCostUsage(activeDoc.costUsage, res.cost_usage),
      });
      if (res.cost_usage?.cost_cny) onNotify?.("本次改写花费 " + formatCny(res.cost_usage.cost_cny));
    } catch (error) {
      onNotify?.(error instanceof Error ? error.message : "修改失败，请重试");
    } finally {
      setRevising(false);
    }
  }

  async function handleCopyFull() {
    if (!activeDoc) return;
    const copied = await copyTextToClipboard(`${activeDoc.title.trim()}\n\n${activeDoc.body.trim()}`);
    onNotify?.(copied ? "已复制全文" : "浏览器未允许自动复制，请手动全选复制");
  }

  function handleRestore() {
    if (!activeDoc || !window.confirm("恢复将覆盖当前文稿中未保存的修改。继续吗？")) return;
    updateActiveDoc({
      title: activeDoc.originalTitle,
      body: activeDoc.originalBody,
      saved: false,
    });
    onNotify?.("已恢复原稿");
  }

  async function handleSave() {
    if (!activeDoc || !onSaveToHistory || saving) return;
    setSavingId(activeDoc.id);
    try {
      const safety = analyzeScriptRedlines(activeDoc.body, activeDoc.title, effectiveRedlineConfig);
      const record: StoredScriptRecordPayload = {
        id: activeDoc.id,
        sourceJobId: activeDoc.jobId,
        title: activeDoc.title.trim() || docTopic || "未命名口播稿",
        topic: docTopic || activeDoc.title.trim(),
        ipProfileId: source?.ip_profile_id || loadedScript?.ipProfileId || confirmedIp,
        country: docCountries[0] || (source ? "" : loadedScript?.country) || "",
        countries: docCountries,
        schools: docSchools,
        audience: docAudience,
        architectureId: activeDoc.architectureId,
        stylePackId: activeDocPack.pack_id,
        stylePackName: activeDocPack.display_name,
        paragraphs: bodyToParagraphs(activeDoc.body),
        officialFindings: activeDoc.officialFindings,
        criticScore: safety.overallScore,
        criticPassed: safety.passed,
        modeUsed: activeDoc.modeUsed || apiMode,
        costCny: activeDoc.costCny,
        updatedAt: new Date().toISOString(),
      };
      await onSaveToHistory(record);
      setDocsByArch(prev => {
        const current = prev[activeArchId];
        if (current?.id !== activeDoc.id) return prev;
        const nextDocs = { ...prev, [activeArchId]: { ...current,
          saved: current.title === activeDoc.title && current.body === activeDoc.body,
          syncFailed: false, originalTitle: activeDoc.title, originalBody: activeDoc.body,
        } };
        if (!Object.values(nextDocs).some(d => !d.saved)) {
          clearStashedDraft(accountKey);
          setStashedDraft(null);
        }
        return nextDocs;
      });
    } catch (error) {
      updateActiveDoc({ saved: false, syncFailed: true });
      onNotify?.(error instanceof Error ? error.message : "保存失败，请重试");
    } finally {
      setSavingId("");
    }
  }

  async function handleExportWord() {
    if (!activeDoc || exporting) return;
    if (!apiConnected) {
      onNotify?.("请恢复连接后再导出");
      return;
    }
    setExporting(true);
    try {
      const blob = await exportDocxBlob({
        script_id: loadedScript?.id === activeDoc.id ? activeDoc.id : undefined,
        job_id: activeDoc.jobId,
        title: activeDoc.title.trim() || "口播稿",
        topic: docTopic,
        architecture_id: activeDoc.architectureId,
        style_pack_id: activeDocPack.pack_id,
        paragraphs: bodyToParagraphs(activeDoc.body),
        official_findings: activeDoc.officialFindings,
      });
      triggerBlobDownload(blob, (activeDoc.title.trim() || "口播稿").replace(/[<>:"/\\|?*]/g, "_") + ".docx");
    } catch (error) {
      onNotify?.(error instanceof Error ? error.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  const orderedTabArchIds = batchItems.length
    ? batchItems.map(i => i.architecture_id)
    : Object.keys(docsByArch);

  const showResumeDraftBanner = Boolean(stashedDraft && !usingStashBannerHidden);

  return <section className={step === 0 ? "wb-creation-home" : "wb-content"}>
    {showResumeDraftBanner && stashedDraft && (
      <div
        role="status"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          flexWrap: "wrap",
          padding: "10px 14px",
          marginBottom: 14,
          borderRadius: 12,
          border: "1px solid var(--border-strong)",
          background: "var(--bg-card)",
          fontSize: 13.5,
        }}
      >
        <span>
          已暂存上次草稿：<strong>{stashedDraft.label}</strong>
          {stashedDraft.at ? `（${formatDraftTime(stashedDraft.at)} 暂存）` : ""}
        </span>
        <div style={{ display: "flex", gap: 8 }}>
          <button type="button" className="wb-primary" style={{ minHeight: 32, paddingInline: 12 }} onClick={applyStashedDraft}>
            继续编辑
          </button>
          <button type="button" className="wb-chip" style={{ minHeight: 32 }} onClick={discardStashedDraft}>
            丢弃
          </button>
        </div>
      </div>
    )}
    {step > 0 && <ol className="wb-stepper">{steps.map((name, i) => <li key={name}>
      <button className="wb-nav-btn" style={{ width: "auto", paddingInline: 4 }}
        disabled={busy || comparing || (i === 2 && !orderedTabArchIds.length) || (i === 1 && !topic.trim())}
        aria-current={step === i ? "step" : undefined}
        onClick={() => i === 1 ? goToArchStep() : setStep(i)}>0{i + 1} {name}</button>
    </li>)}</ol>}

    {step === 0 && <>
      <header className="wb-home-hero">
        <h1><AudioLines aria-hidden="true" size={34} />{homeMode === "write" ? "今天想聊点什么？" : "拆解博主"}</h1>
        <div className="wb-home-mode-switch" role="tablist" aria-label="选择首页工作模式" onKeyDown={event => {
          if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
          event.preventDefault();
          const next = event.currentTarget.querySelector<HTMLButtonElement>('[aria-selected="false"]');
          next?.focus();
          next?.click();
        }}>
          <button type="button" role="tab" className="wb-home-mode-btn" aria-selected={homeMode === "write"}
            onClick={() => setHomeMode("write")}>
            <PenLine size={16} /> 写口播稿
          </button>
          <button type="button" role="tab" className="wb-home-mode-btn" aria-selected={homeMode === "disassemble"}
            onClick={() => setHomeMode("disassemble")}>
            <ScanLine size={16} /> 拆解博主
          </button>
        </div>
      </header>
      {homeMode === "disassemble" ? (
        <DisassemblyStudioView
          accountId={accountKey.split("/")[1]}
          embedded
          stylePacks={availableStylePacks}
          apiMode={apiMode}
          isAdmin={isAdmin}
          onStylePacksChanged={async () => { await onRulesChanged?.(); }}
          onUseStylePack={packId => {
            handleSelectStylePack(packId);
            setHomeMode("write");
            onNotify?.("已切换至该博主风格，输入选题即可出稿");
          }}
          onNotify={msg => onNotify?.(msg)}
        />
      ) : <>
      <div className="wb-fusion-intake">
        <div className="studio-persona">
          <label>
            <UserCircle2 size={17} />
            <span>{validIp ? activeIpProfile.name.replace("（不限行业）", "") : "请重新选择 IP"}</span>
            <ChevronDown size={14} />
            <select aria-label="创作 IP" value={validIp ? ipProfileId : ""} onChange={e => handleSelectIpProfile(e.target.value)}>
              {!validIp && <option value="" disabled>请重新选择 IP</option>}
              {ipProfiles.map(ip => <option key={ip.profile_id} value={ip.profile_id}>{ip.name}</option>)}
            </select>
          </label>
          {validIp && !activeIpProfile.is_builtin && activeIpProfile.can_edit !== false && <button aria-label="编辑 IP" onClick={() => { setEditingIp(activeIpProfile); setIpModalOpen(true); }}><Pencil size={14} /></button>}
          <button onClick={() => { setEditingIp(null); setIpModalOpen(true); }}><Plus size={15} />新建 IP</button>
          {undoTopic && <button className="studio-undo" onClick={() => restoreTopic(undoTopic)}><RotateCcw size={14} />撤销换题</button>}
        </div>
        <textarea ref={topicInput} aria-label="口播选题" value={topic} rows={3}
          placeholder={activeIndustryPreset.placeholder}
          onChange={e => {
            const next = e.target.value;
            if (selectedHotNews && !retainsNews(selectedHotNews.suggested_topic, next)) {
              setUndoTopic(currentTopic());
              setSelectedHotNews(null);
            }
            setTopic(next);
          }}
          onKeyDown={e => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !e.nativeEvent.isComposing) goToArchStep(); }} />
        {selectedHotNews && (
          <div className="wb-hot-news-selected">
            <Flame size={14} aria-hidden="true" />
            <span>已关联热点：{selectedHotNews.headline}</span>
            <button
              type="button"
              className="wb-hot-news-clear"
              aria-label="取消关联热点"
              onClick={() => setSelectedHotNews(null)}
            >
              <X size={13} />
            </button>
          </div>
        )}
        <div className="wb-intake-actions">
          <button className="studio-options" aria-expanded={advanced} onClick={() => { setAdvanced(!advanced); setFilter(null); }}>
            <SlidersHorizontal size={16} />写稿设置<ChevronDown size={14} />
          </button>
          <button className="wb-primary" disabled={!topic.trim() || !validIp} onClick={goToArchStep}>选择讲法 <ArrowRight size={17} /></button>
        </div>
        <div className="studio-advanced" inert={!advanced}><div>
        <div className="wb-intake-controls">
          <button className="wb-chip" aria-label="选择对标博主风格" aria-expanded={filter === "pack"} onClick={() => setFilter(filter === "pack" ? null : "pack")}>
            <span>风格：{activeStylePack.short_name || activeStylePack.display_name}</span><ChevronDown size={14} /></button>
          {isStudyAbroad && <>
            <button className="wb-chip" aria-label="选择国家或地区" aria-expanded={filter === "country"} onClick={() => setFilter(filter === "country" ? null : "country")}>
              <span>{countryLabel || "国家 / 地区"}</span><ChevronDown size={14} /></button>
            <button className="wb-chip" aria-label="选择目标院校" aria-expanded={filter === "school"} onClick={() => setFilter(filter === "school" ? null : "school")}>
              <span>{selectedSchools.map(s => s.name).join("、") || "目标院校"}</span><ChevronDown size={14} /></button>
          </>}
          <button className="wb-chip" aria-label="选择目标受众" aria-expanded={filter === "audience"} onClick={() => setFilter(filter === "audience" ? null : "audience")}>
            <span>{(isStudyAbroad ? (audience.length || extra.trim()) : extra.trim()) ? readership : "受众补充"}</span><ChevronDown size={14} /></button>
          <button className="wb-chip" aria-label="选择自然流结尾模式" aria-expanded={filter === "traffic"} onClick={() => setFilter(filter === "traffic" ? null : "traffic")}>
            <span>结尾：{trafficMode === "pure_organic" ? "纯自然流" : "轻互动"}</span><ChevronDown size={14} /></button>
          {isStudyAbroad && activeStylePack.is_default && (
            <button className="wb-chip" aria-label="选择语气风格" aria-expanded={filter === "style"} onClick={() => setFilter(filter === "style" ? null : "style")}>
              <span>语气：{activeStyleMeta?.name || "标准均衡版"}</span><ChevronDown size={14} /></button>
          )}
        </div>
        {filter && <div className="wb-intake-options">
          {filter === "pack" && <section>
            <h3>选择口播风格</h3>
            <div className="wb-style-pack-grid">
              {availableStylePacks.map(pack => {
                const active = pack.pack_id === activeStylePack.pack_id;
                return (
                  <button key={pack.pack_id} type="button" className="wb-style-pack-option" aria-pressed={active}
                    onClick={() => handleSelectStylePack(pack.pack_id)}>
                    <div className="wb-style-pack-option-top">
                      <strong>{pack.short_name || pack.display_name}</strong>
                      <div style={{ display: "inline-flex", gap: 4 }}>
                        {pack.visibility === "personal" && <span className="wb-arch-badge">个人</span>}
                        <span className="wb-arch-badge">{pack.archetype_label}</span>
                      </div>
                    </div>
                    <div className="wb-style-pack-option-meta">
                      <span>{pack.length_policy.target_min_chars}–{pack.length_policy.target_max_chars} 字</span>
                      <span>·</span>
                      <span>{pack.architectures.length} 套架构</span>
                    </div>
                    {pack.notes && <p className="wb-style-pack-option-desc">{pack.notes}</p>}
                  </button>
                );
              })}
            </div>
          </section>}
          {isStudyAbroad && (filter === "country" || (filter === "school" && !countries.length)) &&
            <Chips label="国家 / 地区" items={catalog} selected={countries} onToggle={id => {
              setCountries(toggle(countries, id));
              if (countries.includes(id)) setSchools(schoolIds.filter(s => !catalog.find(c => c.id === id)?.schools.some(item => item.id === s)));
            }} />}
          {isStudyAbroad && filter === "school" && countries.length > 0 && <Chips label="目标院校" items={availableSchools} selected={schoolIds} onToggle={id => setSchools(toggle(schoolIds, id))} />}
          {filter === "audience" && (isStudyAbroad ? <>
            <Chips label="目标受众" items={TARGET_AUDIENCES} selected={audience} onToggle={id => setAudience(toggle(audience, id))} />
            <button className="wb-rewrite" aria-expanded={customAudienceOpen} onClick={() => setCustomAudienceOpen(!customAudienceOpen)}>+ 自定义人群</button>
            {customAudienceOpen && <input autoFocus className="wb-field" aria-label="自定义人群" placeholder="输入自定义人群" value={extra} onChange={e => setExtra(e.target.value)} />}
          </> : (
            <div className="wb-disassembly-field">
              <span>针对谁讲？（留空则默认：{activeIpProfile.target_audience}）</span>
              <input autoFocus className="wb-field" aria-label="目标受众" placeholder="例如：预算20万准备买第一台电车的家庭" value={extra} onChange={e => setExtra(e.target.value)} />
            </div>
          ))}
          {filter === "traffic" && <section>
            <h3>自然流结尾模式</h3>
            <div className="wb-chips">
              <button className="wb-chip" aria-pressed={trafficMode === "pure_organic"}
                title="纯自然流，零私信零推销，用观点金句自然收尾"
                onClick={() => { trafficChosen.current = true; setTrafficMode("pure_organic"); setFilter(null); }}>
                纯自然流（无钩子）
              </button>
              <button className="wb-chip" aria-pressed={trafficMode === "organic_soft_hook"}
                title="干货为主，仅末尾 1 句自然引导评论区或私信互动"
                onClick={() => { trafficChosen.current = true; setTrafficMode("organic_soft_hook"); setFilter(null); }}>
                自然流（轻互动钩子）
              </button>
            </div>
          </section>}
          {isStudyAbroad && filter === "style" && <section>
            <h3>语气风格包</h3>
            <div className="wb-chips">
              {availableStyles.map(style => (
                <button key={style.id} className="wb-chip" aria-pressed={styleProfileId === style.id}
                  title={style.description}
                  onClick={() => { setStyleProfileId(style.id); setFilter(null); }}>
                  {style.name}
                </button>
              ))}
            </div>
          </section>}
        </div>}
        </div></div>
      </div>
      <div className="wb-home-links"><Lightbulb size={16} aria-label="选题灵感" />
        {isStudyAbroad ? (
          PRESET_TOPICS.slice(0, 3).map(p => <button key={p.id} onClick={() => selectPreset(p)}>{p.title}</button>)
        ) : (
          activeIndustryPreset.sample_topics.slice(0, 3).map(sample => (
            <button key={sample} onClick={() => { replaceTopic(sample); }}>{sample}</button>
          ))
        )}
      </div>
      <IPProfileModal
        open={ipModalOpen}
        editing={editingIp}
        industries={industryPresets}
        onClose={() => setIpModalOpen(false)}
        onSaved={saved => {
          setIpProfiles(prev => {
            const exists = prev.some(p => p.profile_id === saved.profile_id);
            return exists ? prev.map(p => p.profile_id === saved.profile_id ? saved : p) : [...prev, saved];
          });
          handleSelectIpProfile(saved.profile_id, saved);
        }}
        onDeleted={deletedId => {
          setIpProfiles(prev => prev.filter(p => p.profile_id !== deletedId));
          if (ipProfileId === deletedId) handleSelectIpProfile("general_creator");
        }}
        onNotify={msg => onNotify?.(msg)}
      />
      <HotNewsStrip
        apiConnected={Boolean(apiConnected)}
        selectedNewsId={selectedHotNews?.id}
        onSelectNews={selectHotNews}
        onNotify={onNotify}
      />
      <section className="wb-home-recent">
        <header><h2>最近更新</h2><button disabled={!onOpenPage} onClick={() => onOpenPage?.("history")}>查看全部 →</button></header>
        {recentScripts.length ? <ul>{recentScripts.slice(0, 3).map(script => <li key={script.id}>
          <button disabled={!onOpenHistoryScript} onClick={() => onOpenHistoryScript?.(script)}><FileText size={16} />{script.title}</button>
        </li>)}</ul> : <p className="wb-empty">暂无历史文稿</p>}
      </section>
      </>}
    </>}

    {step === 1 && <>
      <section className="studio-confirm">
        <header><h1>选择讲法</h1>
          <select aria-label="切换口播风格" value={activeStylePack.pack_id} disabled={busy} onChange={e => handleSelectStylePack(e.target.value)}>
            {availableStylePacks.map(p => <option key={p.pack_id} value={p.pack_id}>{p.short_name || p.display_name} · {p.format_label}</option>)}
          </select>
        </header>
        <p className="studio-topic">{topic}</p>
        <div className="studio-choices">
          {visibleChoices.map((a, i) => {
            const [name, description] = approaches[a.id] || [a.name, a.tagline];
            const checked = chosen.includes(a.id);
            return <article key={a.id} data-selected={checked}>
              <button className="studio-check" aria-pressed={checked} disabled={busy} onClick={() => setSelectedArchs(prev => toggle(prev, a.id))}>
                <span className="studio-checkmark">{checked && <Check size={14} />}</span>
                <strong>{name}</strong>
                {i === 0 && <small>首选</small>}
                <span className="studio-description">{description}</span>
              </button>
              <button className="studio-example" disabled={busy} onClick={() => setDrawer(a)}>查看示例 <ArrowRight size={14} /></button>
            </article>;
          })}
        </div>
        {!ranked.length && <p role="status">此风格暂无可用讲法，请切换风格</p>}
        {ranked.length > 3 && <button className="studio-options" disabled={busy} aria-expanded={showMore} onClick={() => setShowMore(!showMore)}>
          {showMore ? "收起" : "更多讲法"} <ChevronDown size={15} />
        </button>}
        <dl className="studio-summary">
          <dt>已选讲法</dt><dd aria-live="polite">{chosen.map(id => approaches[id]?.[0] || ranked.find(a => a.id === id)?.name).join("、") || "尚未选择"}</dd>
          <dt>资料范围</dt><dd>{activeIpProfile.name} · {apiMode === "mock" ? "演示数据" : isStudyAbroad ? "公开信息、留学资料" : "公开信息"}{countryLabel && " · " + countryLabel}</dd>
          {selectedHotNews && <><dt>关联热点</dt><dd>{selectedHotNews.headline}</dd></>}
          <dt>预计口播</dt><dd>每篇约 {Math.ceil(policy.target_min_chars / 4)}–{Math.ceil(policy.target_max_chars / 4)} 秒 · {apiMode === "mock" ? "演示模式" : "按实际模型用量计费"}</dd>
        </dl>
        <footer>
          <button className="studio-options" disabled={busy} onClick={() => setStep(0)}>返回修改选题</button>
          <button className="wb-primary" disabled={!chosen.length || busy || !validIp} onClick={() => void startBatchGeneration()}>
            {submitting ? <><Loader2 size={16} />提交中…</> : <><Sparkles size={16} />生成 {chosen.length} 篇</>}
          </button>
        </footer>
      </section>
    </>}

    {step === 2 && <>
      <div className="wb-batch-header">
        <div className="wb-batch-tabs" role="tablist" aria-label="已选架构文稿切换">
          {orderedTabArchIds.map(aid => {
            const item = batchItems.find(b => b.architecture_id === aid);
            const doc = docsByArch[aid];
            const label = item?.architecture_name || doc?.architectureName || ARCHITECTURES.find(a => a.id === aid)?.name || aid;
            const status = item?.status || (doc ? "done" : "running");
            return <button key={aid} disabled={comparing || revising || extractingRule || submitting} role="tab" className="wb-batch-tab" aria-selected={activeArchId === aid}
              onClick={() => { setActiveArchId(aid); setReviseOpen(false); setRuleWorkspaceMode("normal"); }}>
              <span>{approaches[aid]?.[0] || label}</span>
              {status === "running" || status === "queued"
                ? <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} />
                : status === "done" ? <Check size={14} color="var(--status-success)" /> : <span style={{ color: "var(--status-error)" }}>!</span>}
            </button>;
          })}
        </div>
      </div>

      {pollPaused && <div className="wb-chips" role="alert">
        无法获取任务进度
        <button className="wb-chip" onClick={() => setPollPaused(false)}>重新查询</button>
        <button className="wb-chip" onClick={() => {
          if (!window.confirm("停止跟踪后无法取回未完成的文稿，后台任务可能仍在运行并计费。继续吗？")) return;
          setJobId(null);
          setPollPaused(false);
          setBatchItems(prev => prev.filter(item => item.status === "done" || item.status === "error"));
          const completed = Object.keys(docsByArch);
          if (completed.length) setActiveArchId(completed[0]); else setStep(1);
        }}>停止跟踪</button>
      </div>}
      {!pollPaused && anyRunning && <div className="wb-batch-progress-list" role="status" aria-live="polite">
        <div style={{ fontWeight: 600, fontSize: 12.5, color: "var(--text-primary)" }}>
          正在并行生成中，先完成的架构可点击上方标签提前审稿
        </div>
        {batchItems.map(item => <div key={item.architecture_id} className="wb-batch-progress-row">
          <div className="wb-batch-progress-meta">
            <span><strong>{item.architecture_name}</strong></span>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span className="wb-batch-stage-pill" data-status={item.status}>{item.stage}</span>
              <span style={{ color: "var(--text-muted)", fontFamily: "var(--font-mono)", fontVariantNumeric: "tabular-nums" }}>
                {formatDurationClock(item.elapsed_seconds)}
              </span>
              {item.status === "done" && (item.script?.cost_usage?.cost_cny ?? 0) > 0 && (
                <span>花费 {formatCny(item.script!.cost_usage!.cost_cny)}</span>
              )}
            </div>
          </div>
          <div className="wb-micro-steps">
            {resolveMicroSteps(item).map(stepItem => (
              <div key={stepItem.label} className="wb-micro-step" data-state={stepItem.state}>{stepItem.label}</div>
            ))}
          </div>
        </div>)}
      </div>}

      {!pollPaused && !activeDoc && activeBatchItem && (activeBatchItem.status === "running" || activeBatchItem.status === "queued") && (
        <div className="wb-script-card">
          <div className="wb-script-card-head">
            <span className="wb-script-style-label"><strong>{activeBatchItem.architecture_name}</strong></span>
          </div>
          <div className="wb-empty" style={{ padding: "72px 24px" }}>
            <p style={{ fontSize: 15, fontWeight: 600, color: "var(--text-primary)", margin: "0 0 8px" }}>
              {activeBatchItem.stage}…
            </p>
            <p style={{ margin: 0, color: "var(--text-muted)", fontFamily: "var(--font-mono)", fontSize: 12.5 }}>
              已运行 {formatDurationClock(activeBatchItem.elapsed_seconds)}
            </p>
          </div>
        </div>
      )}

      {!activeDoc && activeBatchItem?.status === "error" && (
        <div className="wb-script-card">
          <div className="wb-empty" style={{ padding: "56px 24px", color: "var(--status-error)" }}>
            <p style={{ fontWeight: 600, margin: "0 0 8px" }}>{activeBatchItem.architecture_name} 生成失败</p>
            <p style={{ margin: "0 0 16px", fontSize: 13 }}>{activeBatchItem.error}</p>
            <button className="wb-primary" disabled={busy || !apiConnected} onClick={() => void startBatchGeneration(activeArchId)}>仅重试本篇</button>
          </div>
        </div>
      )}

      {activeDoc && report && <>
        {!comparing && !revising && hardSafetyItems.length > 0 && <section className="wb-safety-bar" data-state="alert">
          <div className="wb-safety-summary">
            <span style={{ color: "var(--status-error)", fontWeight: 600 }}>
              表达提醒　{hardSafetyItems.map(item => item.matches.length ? item.matches.map(match =>
                <button key={item.id + match} className="studio-issue" onClick={() => locateMatch(match)}>{match}</button>
              ) : item.detail)}
            </span>
            {hardSafetyItems.some(i => i.id === "style") && (
              <button type="button" className="wb-rewrite" style={{ marginTop: 0 }} onClick={() => {
                const cleaned = autoCleanAiStyle(activeDoc.body);
                if (cleaned !== activeDoc.body) {
                  updateActiveDoc({ body: cleaned, saved: false });
                  onNotify?.("已一键清理");
                }
              }}>一键清理</button>
            )}
          </div>
        </section>}

        <article className="wb-script-card">
          <header className="wb-script-card-head">
            <span className="wb-script-style-label" style={{ display: "inline-flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <strong>{approaches[activeDoc.architectureId]?.[0] || activeDoc.architectureName}</strong>
              {activeDoc.modeUsed === "mock" && <span>演示稿</span>}
              <span className="wb-arch-badge">{activeDocPack.short_name || activeDocPack.display_name} · {activeDocPack.format_label}</span>
            </span>
            {!comparing && <div className="wb-script-head-actions">
              <button type="button" className="wb-script-outline-btn"
                data-active={ruleWorkspaceMode === "annotations"}
                disabled={revising || extractingRule} onClick={openAnnotationsMode}>
                批注模式{activeAnnotations.length ? ` (${activeAnnotations.length})` : ""}
              </button>
              <button type="button" className="wb-script-outline-btn"
                disabled={revising || extractingRule} onClick={openDirectEditMode}>
                微调文稿
              </button>
              <button type="button" className="wb-script-outline-btn" disabled={exporting} onClick={handleExportWord}>
                {exporting ? "导出中…" : "导出 Word"}
              </button>
              <button type="button" className="wb-script-soft-btn" disabled={revising}
                onClick={() => { setRuleWorkspaceMode("normal"); setReviseOpen(prev => !prev); }}>
                {revising ? "修改中…" : "AI 改写"}
              </button>
            </div>}
          </header>

          {ruleWorkspaceMode === "annotations" && (
            <ScriptAnnotationWorkspace
              title={activeDoc.title}
              body={activeDoc.body}
              authorName={operatorName || (isAdmin ? "管理员" : "运营同事")}
              annotations={activeAnnotations}
              extracting={extractingRule}
              onChangeAnnotations={next => setAnnotationsByArch(prev => ({ ...prev, [activeArchId]: next }))}
              onExtractRules={() => void handleExtractFromMode("annotations")}
              onClose={() => setRuleWorkspaceMode("normal")}
            />
          )}

          {ruleWorkspaceMode === "direct_edit" && (
            <ScriptDirectEditWorkspace
              preview={preview}
              onApply={() => {
                if (preview && legacyIp) setConfirmedIp(legacyIp);
                updateActiveDoc({ title: directEditTitle, body: directEditBody, saved: false,
                  conversationId: preview ? previewConversation ?? activeDoc.conversationId : activeDoc.conversationId });
                setRuleWorkspaceMode("normal");
              }}
              originalTitle={activeDoc.title}
              originalBody={activeDoc.body}
              revisedTitle={directEditTitle}
              revisedBody={directEditBody}
              userNote={directEditNote}
              extracting={extractingRule}
              onChangeRevisedTitle={setDirectEditTitle}
              onChangeRevisedBody={setDirectEditBody}
              onChangeUserNote={setDirectEditNote}
              onExtractRules={() => void handleExtractFromMode("direct_edit")}
              onClose={() => setRuleWorkspaceMode("normal")}
            />
          )}

          {ruleWorkspaceMode === "normal" && reviseOpen && <div className="wb-script-revise-bar">
            {!source && !loadedScript?.ipProfileId ? (
              <label>原稿未记录 IP，改写使用
                <select className="wb-field" aria-label="改写 IP" value={legacyIp} onChange={e => setLegacyIp(e.target.value)} disabled={revising}>
                  <option value="">请选择 IP</option>
                  {ipProfiles.map(ip => <option key={ip.profile_id} value={ip.profile_id}>{ip.name}</option>)}
                </select>
              </label>
            ) : <span>{docIp ? "改写 IP · " + docIp.name : "原 IP 不可用，暂时无法改写"}</span>}
            <div className="wb-quick-revise-chips">
              <span>快捷精修：</span>
              {QUICK_REVISE_PRESETS.map(preset => {
                const inst = preset.label === "精简压缩啰嗦句"
                  ? `删掉重复铺垫和原地复读段落，把整篇收紧到 ${activeDocPack.length_policy.target_min_chars}-${activeDocPack.length_policy.target_max_chars} 字高密度口播`
                  : preset.instruction;
                return (
                  <button key={preset.label} type="button" disabled={revising || !docIp}
                    onClick={() => { setReviseInput(inst); void handleRevise(inst); }}>
                    {preset.label}
                  </button>
                );
              })}
            </div>
            <div className="wb-script-revise-row">
              <input aria-label="改写要求" autoFocus disabled={revising} value={reviseInput}
                placeholder="输入对本稿的修改意见，例如：把第2段案例精简成2句、语气再干脆一点…"
                onChange={e => setReviseInput(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing) void handleRevise(); }} />
              <button type="button" className="wb-primary" style={{ minHeight: 34 }}
                disabled={!reviseInput.trim() || revising || !docIp} onClick={() => void handleRevise()}>
                {revising ? "精修中…" : "预览改写"}
              </button>
            </div>
          </div>}

          {ruleWorkspaceMode === "normal" && <div className="wb-script-card-body">
            <div className="wb-script-meta-row">
              <div className="wb-meta-stats">
                <span>{report.stats.charCount} 字（建议 {activeDocPack.length_policy.target_min_chars}–{activeDocPack.length_policy.target_max_chars} 字）</span>
                <span>·</span>
                <span className="wb-title-counter" data-over={report.stats.titleCharCount > maxTitleLimit}>
                  标题 {report.stats.titleCharCount} / {maxTitleLimit} 字
                </span>
                <span>·</span>
                <span>约 {report.stats.estimatedSeconds} 秒</span>
                {activeDoc.costCny != null && (activeDoc.costCny > 0 || activeDoc.modeUsed === "live") && <>
                  <span>·</span>
                  <span className="wb-cost-badge" title={formatCostTooltip(activeDoc.costUsage)}>本次花费 {formatCny(activeDoc.costCny)}</span>
                </>}
              </div>
              <span role="status" className="wb-script-save-state" data-dirty={!activeDoc.saved}>
                {savingId === activeDoc.id ? "同步中…" : activeDoc.syncFailed ? "同步失败" : activeDoc.saved ? (apiConnected ? "已同步" : "离线") : "草稿"}
              </span>
            </div>

            <textarea ref={titleInput} rows={1} className="wb-script-title-input" readOnly={revising} aria-label="文稿标题" value={activeDoc.title}
              placeholder="文稿标题" onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing) e.preventDefault(); }}
              onChange={e => updateActiveDoc({ title: e.target.value.replace(/[\r\n]+/g, " "), saved: false })} />

            <textarea ref={bodyInput} className="wb-script-body-textarea" readOnly={revising} aria-label="口播稿正文" value={activeDoc.body}
              rows={Math.max(12, Math.min(28, activeDoc.body.split("\n").length + 4))}
              placeholder="直接在此处自由修改口播稿内容…"
              onChange={e => updateActiveDoc({ body: e.target.value, saved: false })} />

            <div className="studio-checks">
              {sources.length > 0 && <details>
                <summary>
                  企业知识库来源 · {new Set(sources.map(s => s.title)).size} 份
                  {sources.some(s => s.grade === "drift_warning") ? "（含偏移提醒）" : ""}
                </summary>
                {sources.map((entry, i) => {
                  const gradeText =
                    entry.grade === "exact"
                      ? "🟢 原文一致"
                      : entry.grade === "paraphrased"
                        ? "🔵 依据改写"
                        : entry.grade === "drift_warning"
                          ? "🟡 偏移提醒"
                          : "";
                  return (
                    <p key={i}>
                      <strong>{entry.title}</strong>
                      {gradeText && <span style={{ marginLeft: 8, fontSize: 12 }}>{gradeText}</span>}
                      {entry.note && <span style={{ marginLeft: 6, fontSize: 12, color: "#925412" }}>（{entry.note}）</span>}
                      <br />
                      {entry.sentence}
                    </p>
                  );
                })}
              </details>}
              {claimWarnings.length > 0 && <details open>
                <summary style={{ color: "#925412" }}>⚠️ 推算与断言防错提醒 · {claimWarnings.length} 条</summary>
                {claimWarnings.map((w, i) => (
                  <p key={i} data-status="warning">
                    <strong>{w.message}</strong>
                    {w.sentence && <><br />{w.sentence}</>}
                  </p>
                ))}
              </details>}
              <details><summary>公开依据 · {activeDoc.officialFindings.some(f => f.conflictNote) ? "来源冲突" : "待核实"}</summary>
                {!activeDoc.officialFindings.length && <p>暂无可追溯来源</p>}
                {activeDoc.officialFindings.map((finding, i) => <p key={i}>
                  {/^https?:\/\//i.test(finding.url) && <a href={finding.url} target="_blank" rel="noopener noreferrer">{finding.domain || "原文"} ↗ </a>}
                  {formatFindingSummary(finding.summary)} {finding.conflictNote && <strong>{finding.conflictNote}</strong>}
                </p>)}
              </details>
              <details><summary>表达检查 · 当前 {report.overallScore} 分</summary>
                {loadedScript?.id === activeDoc.id && loadedScript.criticScore != null && <p>历史记录 {loadedScript.criticScore} 分</p>}
                {report.items.map(item => <p key={item.id} data-status={item.status}><strong>{item.name}</strong>　{item.detail} {item.matches.filter(m => !item.detail.includes(m)).join("、")}</p>)}
              </details>
            </div>
          </div>}

          {ruleWorkspaceMode === "normal" && <footer className="wb-script-card-foot">
            <div className="wb-script-foot-left">
              <button type="button" className="wb-script-ghost-btn" onClick={handleCopyFull}>
                <Copy size={15} />复制全文
              </button>
              <button type="button" className="wb-script-ghost-btn"
                disabled={revising || activeDoc.title === activeDoc.originalTitle && activeDoc.body === activeDoc.originalBody}
                onClick={handleRestore}>
                <RotateCcw size={15} />恢复版本
              </button>
            </div>
            <button type="button" className="wb-script-save-btn" data-dirty={!activeDoc.saved}
              disabled={saving || revising || !onSaveToHistory || !activeDoc.body.trim()}
              onClick={handleSave}>
              {saving ? "保存中…" : "保存口播稿"}
            </button>
          </footer>}
        </article>
      </>}
    </>}

    {drawer && <ArchitectureDrawer architecture={drawer} onClose={() => setDrawer(null)}
      onSelect={() => {
        setSelectedArchs(prev => prev.includes(drawer.id) ? prev : [...prev, drawer.id]);
        setDrawer(null);
      }} />}
    {activeExtraction && activeDoc && (
      <RuleProposalModal
        sourceRef={{ script_id: loadedScript?.id === activeDoc.id ? activeDoc.id : undefined,
          job_id: activeDoc.jobId, ip_profile_id: docIpId || undefined, style_pack_id: activeDocPack.pack_id }}
        extraction={activeExtraction}
        topic={docTopic || activeDoc.title}
        originalTitle={activeDoc.title}
        originalBody={activeDoc.body}
        annotations={activeAnnotations}
        revisedTitle={directEditTitle}
        revisedBody={directEditBody}
        userNote={directEditNote}
        architectureId={activeDoc.architectureId}
        styleProfileId={source?.style_profile_id || "standard_balanced"}
        targetCountries={docCountries}
        targetSchools={docSchools}
        targetAudience={docAudience}
        apiMode={apiMode}
        isAdmin={isAdmin}
        onUpdateExtraction={setActiveExtraction}
        onClose={() => setActiveExtraction(null)}
        onSubmitted={async () => {
          setActiveExtraction(null);
          await onRulesChanged?.();
        }}
        onNotify={onNotify}
      />
    )}
  </section>;
}
