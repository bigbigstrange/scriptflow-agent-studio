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
  Check, ChevronDown, Copy, FileText, Flame, Loader2, Pencil, Plus, RotateCcw, Sparkles, UserCircle2, X,
} from "lucide-react";
import {
  ARCHITECTURES, COUNTRIES_AND_SCHOOLS, PRESET_TOPICS, TARGET_AUDIENCES,
  type Architecture, type Country, type HistoryScript, type OfficialFinding, type PresetTopic, type ScriptParagraph,
} from "@/data/preview-data";
import { analyzeScriptRedlines, autoCleanAiStyle, type DynamicRedlineConfig } from "@/lib/redline-checker";
import {
  copyTextToClipboard, createClientId, exportDocxBlob, extractRuleProposal, fetchIpProfiles, pollGenerateBatch, reviseScript,
  startGenerateBatch, triggerBlobDownload,
  type ApiMode, type BatchItemState, type CostUsage, type HotNewsItem, type IndustryPreset, type IPProfile, type RuleExtractionResult, type ScriptAnnotation,
  type StoredScriptRecordPayload, type StylePackMeta, type StyleProfileMeta, type TrafficMode,
} from "@/lib/api-client";
import { HotNewsStrip } from "@/components/hot-news-strip";
import { DisassemblyStudioView } from "@/components/disassembly-studio-view";
import { IPProfileModal } from "@/components/ip-profile-modal";
import { RuleProposalModal } from "@/components/rule-proposal-modal";
import { ScriptAnnotationWorkspace } from "@/components/script-annotation-workspace";
import { ScriptDirectEditWorkspace } from "@/components/script-direct-edit-workspace";
import "@/styles/workbench.css";

interface CreateStudioProps {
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
  officialFindings: OfficialFinding[];
  costCny?: number;
  costUsage?: CostUsage;
  modeUsed?: string;
  activeModel?: string;
  saved: boolean;
}

const steps = ["输入选题", "多选文稿架构", "成稿编辑与保存"];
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

function downloadRtf(title: string, body: string) {
  const rtfText = (value: string) => value.replace(/[\\{}]|[^\x20-\x7e]/g, char => {
    if (char === "\n") return "\\line ";
    if ("\\{}".includes(char)) return "\\" + char;
    const code = char.charCodeAt(0);
    return "\\u" + (code > 32767 ? code - 65536 : code) + "?";
  });
  const rtf = "{\\rtf1\\ansi\\uc1\\fs36 " + [title, body].map(rtfText).join("\\par\\par ") + "}";
  const url = URL.createObjectURL(new Blob([rtf], { type: "application/rtf" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = (title.trim() || "留学口播稿").replace(/[<>:"/\\|?*]/g, "_") + ".rtf";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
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
  loadedScript, requestedStylePack, onSaveToHistory, onRulesChanged, onNotify, recentScripts = [], onOpenHistoryScript, onOpenPage, onStepChange,
  countries: catalog = COUNTRIES_AND_SCHOOLS, styleProfiles = DEFAULT_STYLE_PROFILES, stylePacks = [],
  dynamicRedlineConfig, isAdmin = false, operatorName = "", apiConnected, apiMode = "auto",
}: CreateStudioProps) {
  const availableStylePacks = stylePacks.length ? stylePacks : [FALLBACK_XIAOLIN_STYLE_PACK];
  const initialPackId = loadedScript?.stylePackId || "xiaolin";
  const initialPreset = PRESET_TOPICS.find(p => p.id === loadedScript?.id || p.title === loadedScript?.title);
  const [step, setStep] = useState(loadedScript ? 2 : 0);
  const [homeMode, setHomeMode] = useState<"write" | "disassemble">("write");
  const [ipProfiles, setIpProfiles] = useState<IPProfile[]>(FALLBACK_IP_PROFILES);
  const [industryPresets, setIndustryPresets] = useState<IndustryPreset[]>(FALLBACK_INDUSTRIES);
  const [ipProfileId, setIpProfileId] = useState<string>(() => {
    if (loadedScript?.country) return "study_abroad_liying";
    if (typeof window !== "undefined") {
      return window.localStorage.getItem("wb.activeIpProfileId") || "general_creator";
    }
    return "general_creator";
  });
  const [ipModalOpen, setIpModalOpen] = useState(false);
  const [editingIp, setEditingIp] = useState<IPProfile | null>(null);
  const [topic, setTopic] = useState(loadedScript?.topic || loadedScript?.title || "");
  const [countries, setCountries] = useState<string[]>(loadedScript?.countries ?? (loadedScript ? [loadedScript.country].filter(Boolean) : []));
  const [schoolIds, setSchools] = useState<string[]>(loadedScript?.schools ?? initialPreset?.defaultSchools ?? []);
  const [audience, setAudience] = useState<string[]>(initialPreset?.defaultAudienceIds || []);
  const [extra, setExtra] = useState(loadedScript?.audience || "");
  const [stylePackId, setStylePackId] = useState<string>(initialPackId);
  const [styleProfileId, setStyleProfileId] = useState<string>("standard_balanced");
  const [trafficMode, setTrafficMode] = useState<TrafficMode>("pure_organic");
  const [selectedHotNews, setSelectedHotNews] = useState<HotNewsItem | null>(null);
  const [filter, setFilter] = useState<"country" | "school" | "audience" | "style" | "pack" | "traffic" | null>(null);
  const [customAudienceOpen, setCustomAudienceOpen] = useState(false);

  const activeIpProfile = ipProfiles.find(p => p.profile_id === ipProfileId) || ipProfiles[0] || FALLBACK_IP_PROFILES[0];
  const isStudyAbroad = activeIpProfile.industry === "study_abroad";
  const activeIndustryPreset = industryPresets.find(i => i.id === activeIpProfile.industry) || industryPresets[0] || FALLBACK_INDUSTRIES[0];

  useEffect(() => {
    let active = true;
    fetchIpProfiles()
      .then(res => {
        if (!active) return;
        if (res.profiles?.length) setIpProfiles(res.profiles);
        if (res.industries?.length) setIndustryPresets(res.industries);
      })
      .catch(() => {
        // Fallback to built-ins when offline
      });
    return () => { active = false; };
  }, [operatorName]);

  function handleSelectIpProfile(nextId: string) {
    setIpProfileId(nextId);
    if (typeof window !== "undefined") {
      window.localStorage.setItem("wb.activeIpProfileId", nextId);
    }
    const found = ipProfiles.find(p => p.profile_id === nextId);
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
    loadedScript?.architectureId ? [loadedScript.architectureId] : [ARCHITECTURES[0].id]
  );
  const [drawer, setDrawer] = useState<Architecture | null>(null);

  // Batch generation & multi-script docs
  const [batchItems, setBatchItems] = useState<BatchItemState[]>([]);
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
        officialFindings: loadedScript.officialFindings || [],
        modeUsed: loadedScript.modeUsed,
        costCny: loadedScript.costCny ?? undefined,
        saved: true,
      },
    };
  });
  const [activeArchId, setActiveArchId] = useState<string>(() =>
    loadedScript?.architectureId || ARCHITECTURES[0].id
  );
  const [jobId, setJobId] = useState<string | null>(null);
  const [reviseOpen, setReviseOpen] = useState(false);
  const [reviseInput, setReviseInput] = useState("");
  const [revising, setRevising] = useState(false);
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const topicInput = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const main = document.querySelector(".wb-main");
    if (main) main.scrollTop = 0;
    else window.scrollTo({ top: 0 });
  }, [step]);

  useEffect(() => { onStepChange?.(step); }, [step, onStepChange]);

  // Poll batch generation progress until all architectures finish
  useEffect(() => {
    if (!jobId) return;
    let active = true;
    let timer: number;

    async function poll() {
      try {
        const job = await pollGenerateBatch(jobId!);
        if (!active) return;
        setBatchItems(job.items);
        setDocsByArch(prev => {
          const next = { ...prev };
          for (const item of job.items) {
            if (item.status === "done" && item.script && !next[item.architecture_id]) {
              next[item.architecture_id] = {
                id: createClientId(),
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
          if (currItem?.status === "done") return curr;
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
        setJobId(null);
        onNotify?.(err instanceof Error ? err.message : "查询生成进度失败");
      }
    }

    timer = window.setTimeout(poll, 1200);
    return () => { active = false; window.clearTimeout(timer); };
  }, [jobId, onNotify]);

  const selectedCountries = catalog.filter(country => countries.includes(country.id));
  const countryLabel = selectedCountries.map(country => country.name).join("、");
  const availableSchools = selectedCountries.flatMap(country => country.schools);
  const preset = PRESET_TOPICS.find(p => p.title === topic.trim()) ?? (topic === loadedScript?.title ? initialPreset : undefined);
  const selectedSchools = availableSchools.filter(s => schoolIds.includes(s.id));
  const readership = isStudyAbroad
    ? ([extra.trim(), ...TARGET_AUDIENCES.filter(a => audience.includes(a.id)).map(a => a.name)].filter(Boolean).join("、") || activeIpProfile.target_audience || "留学申请学生及家长")
    : (extra.trim() || activeIpProfile.target_audience || "关注该话题的普通观众");
  const recommendedArchId = activeStylePack.is_default || activeStylePack.pack_id === "xiaolin"
    ? recommend(topic + " " + extra, audience, preset)
    : (packArchitectures[0]?.id || ARCHITECTURES[0].id);

  function handleSelectStylePack(nextPackId: string) {
    const nextPack = availableStylePacks.find(p => p.pack_id === nextPackId) || availableStylePacks[0];
    setStylePackId(nextPack.pack_id);
    if (nextPack.is_default || nextPack.pack_id === "xiaolin") {
      setSelectedArchs([recommend(topic + " " + extra, audience, preset)]);
    } else {
      const firstId = nextPack.architectures[0]?.id;
      if (firstId) setSelectedArchs([firstId]);
    }
    setFilter(null);
  }

  function goToArchStep() {
    if (!topic.trim()) return;
    const validIds = new Set(packArchitectures.map(a => a.id));
    setSelectedArchs(prev => {
      const kept = prev.filter(id => validIds.has(id));
      return kept.length ? kept : [recommendedArchId];
    });
    setStep(1);
  }

  function selectPreset(p: PresetTopic) {
    setFilter(null);
    setCustomAudienceOpen(false);
    setSelectedHotNews(null);
    setTopic(p.title);
    setCountries(p.defaultCountries);
    setSchools(p.defaultSchools);
    setAudience(p.defaultAudienceIds);
    setExtra("");
    setSelectedArchs([p.recommendedArchId]);
  }

  function selectHotNews(item: HotNewsItem) {
    setFilter(null);
    setCustomAudienceOpen(false);
    setSelectedHotNews(item);
    setTopic(item.suggested_topic);
    setCountries(item.target_countries.filter(code => catalog.some(c => c.id === code)));
    setSchools([]);
    if (ARCHITECTURES.some(a => a.id === item.recommended_architecture)) {
      setSelectedArchs([item.recommended_architecture]);
    }
    topicInput.current?.focus();
    onNotify?.("已带入热点选题：" + item.headline);
  }

  async function startBatchGeneration() {
    if (!topic.trim() || !selectedArchs.length) return;
    setReviseOpen(false);
    setReviseInput("");
    setDocsByArch({});
    setActiveArchId(selectedArchs[0]);

    if (!apiConnected) {
      const localDocs: Record<string, EditableDoc> = {};
      const localItems: BatchItemState[] = selectedArchs.map(aid => {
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
      setBatchItems(localItems);
      setDocsByArch(localDocs);
      setStep(2);
      return;
    }

    try {
      const job = await startGenerateBatch({
        topic: topic.trim(),
        target_countries: isStudyAbroad ? countries : [],
        target_schools: isStudyAbroad ? schoolIds : [],
        target_audience: readership,
        architecture_ids: selectedArchs,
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
      });
      setBatchItems(job.items);
      setStep(2);
      setJobId(job.job_id);
    } catch (error) {
      onNotify?.(error instanceof Error ? error.message : "启动生成任务失败");
    }
  }

  const activeDoc = docsByArch[activeArchId];
  const activeDocPack = availableStylePacks.find(p => p.pack_id === (activeDoc?.stylePackId || activeStylePack.pack_id)) || activeStylePack;
  const effectiveRedlineConfig: DynamicRedlineConfig | null = {
    ...(dynamicRedlineConfig ?? {}),
    traffic_mode: trafficMode,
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
        source_mode: modeType,
        topic: topic.trim() || activeDoc.title,
        original_title: activeDoc.title,
        original_body: activeDoc.body,
        annotations: modeType === "annotations" ? activeAnnotations : [],
        revised_title: modeType === "direct_edit" ? directEditTitle : "",
        revised_body: modeType === "direct_edit" ? directEditBody : "",
        user_note: modeType === "direct_edit" ? directEditNote.trim() : "",
        architecture_id: activeDoc.architectureId,
        style_profile_id: styleProfileId,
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

  async function handleRevise(customInstruction?: string) {
    const instruction = (customInstruction ?? reviseInput).trim();
    if (!activeDoc || !instruction || revising) return;
    setRevising(true);
    try {
      if (!apiConnected) {
        const nextBody = activeDoc.body + `\n\n（已按要求调整：${instruction}）`;
        updateActiveDoc({ body: nextBody, saved: false });
        setReviseInput("");
        setReviseOpen(false);
        onNotify?.("已按要求更新文稿");
        return;
      }
      const res = await reviseScript({
        title: activeDoc.title,
        body: activeDoc.body,
        instruction,
        architecture_id: activeDoc.architectureId,
        style_profile_id: isStudyAbroad && activeDocPack.is_default ? styleProfileId : null,
        style_pack_id: activeDocPack.pack_id,
        ip_profile_id: activeIpProfile.profile_id,
        conversation_id: activeDoc.conversationId,
        mode: apiMode,
      });
      updateActiveDoc({
        title: res.title,
        body: res.body,
        conversationId: res.conversation_id ?? activeDoc.conversationId,
        costCny: res.cost_usage
          ? Number(((activeDoc.costCny ?? 0) + res.cost_usage.cost_cny).toFixed(4))
          : activeDoc.costCny,
        costUsage: mergeCostUsage(activeDoc.costUsage, res.cost_usage),
        saved: false,
      });
      setReviseInput("");
      setReviseOpen(false);
      onNotify?.(res.cost_usage && res.cost_usage.cost_cny > 0
        ? `已按修改意见精修完成（本次修改花费 ${formatCny(res.cost_usage.cost_cny)}）`
        : "已按修改意见精修完成");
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
    if (!activeDoc) return;
    updateActiveDoc({
      title: activeDoc.originalTitle,
      body: activeDoc.originalBody,
      saved: false,
    });
    onNotify?.("已恢复初始生成版本");
  }

  async function handleSave() {
    if (!activeDoc || !onSaveToHistory || saving) return;
    setSaving(true);
    try {
      const safety = analyzeScriptRedlines(activeDoc.body, activeDoc.title, effectiveRedlineConfig);
      const record: StoredScriptRecordPayload = {
        id: activeDoc.id,
        title: activeDoc.title.trim() || topic.trim() || "未命名口播稿",
        topic: topic.trim() || activeDoc.title.trim(),
        country: countries[0] || "",
        countries,
        schools: schoolIds,
        audience: readership,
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
      updateActiveDoc({
        saved: true,
        originalTitle: activeDoc.title,
        originalBody: activeDoc.body,
      });
      if (!apiConnected) onNotify?.("已保存到历史文稿");
    } catch (error) {
      onNotify?.(error instanceof Error ? error.message : "保存失败，请重试");
    } finally {
      setSaving(false);
    }
  }

  async function handleExportWord() {
    if (!activeDoc || exporting) return;
    if (!apiConnected) {
      downloadRtf(activeDoc.title, activeDoc.body);
      return;
    }
    setExporting(true);
    try {
      const blob = await exportDocxBlob({
        title: activeDoc.title.trim() || "口播稿",
        topic: topic.trim(),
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

  return <section className={step === 0 ? "wb-creation-home" : "wb-content"}>
    {step > 0 && <ol className="wb-stepper">{steps.map((name, i) => <li key={name}>
      <button className="wb-nav-btn" style={{ width: "auto", paddingInline: 4 }}
        disabled={i === 2 && !orderedTabArchIds.length && !anyRunning}
        aria-current={step === i ? "step" : undefined}
        onClick={() => setStep(i)}>0{i + 1} {name}</button>
    </li>)}</ol>}

    {step === 0 && <>
      <header className="wb-home-hero">
        <h1>{homeMode === "write" ? "今天，想创作什么？" : "拆解对标博主"}</h1>
        <p>
          {homeMode === "write"
            ? "输入选题，选择风格与架构，一键生成单人口播稿"
            : "粘贴小红书或抖音博主主页链接，一键提炼爆款口播结构"}
        </p>
        <div className="wb-home-mode-switch" role="tablist" aria-label="选择首页工作模式">
          <button type="button" role="tab" className="wb-home-mode-btn" aria-selected={homeMode === "write"}
            onClick={() => setHomeMode("write")}>
            ✍️ 写口播稿
          </button>
          <button type="button" role="tab" className="wb-home-mode-btn" aria-selected={homeMode === "disassemble"}
            onClick={() => setHomeMode("disassemble")}>
            🔬 拆解对标博主
          </button>
        </div>
      </header>
      {homeMode === "disassemble" ? (
        <DisassemblyStudioView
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
      <div className="wb-ip-bar" aria-label="切换当前创作 IP 身份">
        <span className="wb-ip-bar-label"><UserCircle2 size={14} /> 创作身份</span>
        <div className="wb-ip-pills">
          {ipProfiles.map(profile => {
            const active = profile.profile_id === activeIpProfile.profile_id;
            return (
              <div key={profile.profile_id} className="wb-ip-pill" data-active={active}
                role="button" tabIndex={0}
                onClick={() => handleSelectIpProfile(profile.profile_id)}
                onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); handleSelectIpProfile(profile.profile_id); } }}>
                <span>{profile.name}</span>
                {!profile.is_builtin && (
                  <button
                    type="button"
                    aria-label={`编辑 ${profile.name}`}
                    className="wb-ip-pill-edit"
                    onClick={e => { e.stopPropagation(); setEditingIp(profile); setIpModalOpen(true); }}
                  >
                    <Pencil size={11} />
                  </button>
                )}
              </div>
            );
          })}
          <button
            type="button"
            className="wb-ip-add-btn"
            onClick={() => { setEditingIp(null); setIpModalOpen(true); }}
          >
            <Plus size={13} /> 新建我的 IP
          </button>
        </div>
      </div>

      <div className="wb-fusion-intake">
        <textarea ref={topicInput} aria-label="口播选题" value={topic} rows={3}
          placeholder={activeIndustryPreset.placeholder}
          onChange={e => setTopic(e.target.value)} />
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
            <h3>选择口播风格骨架（仅借结构与语感，内容 100% 归属当前 IP 与选题领域）</h3>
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
                onClick={() => { setTrafficMode("pure_organic"); setFilter(null); }}>
                纯自然流（无钩子）
              </button>
              <button className="wb-chip" aria-pressed={trafficMode === "organic_soft_hook"}
                title="干货为主，仅末尾 1 句自然引导评论区或私信互动"
                onClick={() => { setTrafficMode("organic_soft_hook"); setFilter(null); }}>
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
          <button className="wb-primary" disabled={!topic.trim()} onClick={goToArchStep}>下一步 · 选择文稿架构 →</button>
        </div>
      </div>
      <div className="wb-home-links">
        {isStudyAbroad ? (
          <>
            {PRESET_TOPICS.slice(0, 3).map(p => <button key={p.id} onClick={() => selectPreset(p)}>{p.title}</button>)}
            {isAdmin && <button disabled={!onOpenPage} onClick={() => onOpenPage?.("knowledge")}>留学知识库</button>}
          </>
        ) : (
          activeIndustryPreset.sample_topics.slice(0, 3).map(sample => (
            <button key={sample} onClick={() => { setTopic(sample); topicInput.current?.focus(); }}>{sample}</button>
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
          handleSelectIpProfile(saved.profile_id);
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
        <header><h2>接着上次的灵感</h2><button disabled={!onOpenPage} onClick={() => onOpenPage?.("history")}>查看全部 →</button></header>
        {recentScripts.length ? <ul>{recentScripts.slice(0, 3).map(script => <li key={script.id}>
          <button disabled={!onOpenHistoryScript} onClick={() => onOpenHistoryScript?.(script)}><FileText size={16} />{script.title}</button>
        </li>)}</ul> : <p className="wb-empty">暂无历史文稿</p>}
      </section>
      </>}
    </>}

    {step === 1 && <>
      <div className="wb-style-pack-bar" role="radiogroup" aria-label="切换对标博主风格">
        <span className="wb-style-pack-bar-label">对标博主风格</span>
        <div className="wb-style-pack-pills">
          {availableStylePacks.map(pack => {
            const active = pack.pack_id === activeStylePack.pack_id;
            return (
              <button key={pack.pack_id} type="button" role="radio" aria-checked={active}
                className="wb-style-pack-pill"
                onClick={() => handleSelectStylePack(pack.pack_id)}>
                <strong>{pack.short_name || pack.display_name}</strong>
                <span>{pack.archetype_label} · {pack.length_policy.target_min_chars}–{pack.length_policy.target_max_chars}字</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="wb-arch-toolbar">
        <div>
          <h1 style={{ margin: "0 0 6px" }}>选择文稿架构（支持多选）</h1>
          <p>
            选题：<strong>{topic}</strong> · 风格：<strong>{activeStylePack.short_name}</strong>（{activeStylePack.format_label}，目标 {activeStylePack.length_policy.target_min_chars}–{activeStylePack.length_policy.target_max_chars} 字） · 已选 <strong>{selectedArchs.length}</strong> 个架构
          </p>
        </div>
        <div className="wb-chips">
          <button className="wb-chip" onClick={() => setSelectedArchs(packArchitectures.map(a => a.id))}>全选 {packArchitectures.length} 种</button>
          <button className="wb-chip" onClick={() => setSelectedArchs([recommendedArchId])}>仅选推荐</button>
        </div>
      </div>

      <div className="wb-architectures">
        {packArchitectures.map(a => {
          const checked = selectedArchs.includes(a.id);
          return <article key={a.id} className="wb-architecture-card" aria-pressed={checked}
            style={{ cursor: "pointer" }}
            onClick={() => setSelectedArchs(prev => toggle(prev, a.id))}>
            <div className="wb-arch-card-head">
              <span className="wb-arch-check" aria-hidden="true">{checked && <Check size={13} />}</span>
              {a.id === recommendedArchId && <span className="wb-arch-badge">推荐</span>}
            </div>
            <h3 style={{ margin: "4px 0 6px" }}>{a.name}</h3>
            <p style={{ margin: "0 0 12px", color: "var(--text-secondary)", fontSize: 13 }}>{a.tagline}</p>
            <div className="wb-chips" onClick={e => e.stopPropagation()}>
              <button className="wb-chip" aria-pressed={checked} onClick={() => setSelectedArchs(prev => toggle(prev, a.id))}>
                {checked ? "已勾选" : "勾选"}
              </button>
              <button className="wb-rewrite" style={{ marginTop: 0 }} onClick={() => setDrawer(a)}>查看示例</button>
            </div>
          </article>;
        })}
      </div>

      <div className="wb-chips" style={{ justifyContent: "space-between" }}>
        <button className="wb-chip" onClick={() => setStep(0)}>← 返回修改选题</button>
        <button className="wb-primary" disabled={!selectedArchs.length} onClick={startBatchGeneration}>
          <Sparkles size={16} />
          直接生成 {selectedArchs.length} 篇口播稿 →
        </button>
      </div>
    </>}

    {step === 2 && <>
      <div className="wb-batch-header">
        <div className="wb-batch-tabs" role="tablist" aria-label="已选架构文稿切换">
          {orderedTabArchIds.map(aid => {
            const item = batchItems.find(b => b.architecture_id === aid);
            const doc = docsByArch[aid];
            const label = item?.architecture_name || doc?.architectureName || ARCHITECTURES.find(a => a.id === aid)?.name || aid;
            const status = item?.status || (doc ? "done" : "running");
            return <button key={aid} role="tab" className="wb-batch-tab" aria-selected={activeArchId === aid}
              onClick={() => { setActiveArchId(aid); setReviseOpen(false); setRuleWorkspaceMode("normal"); }}>
              <span>{label}</span>
              {status === "running" || status === "queued"
                ? <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} />
                : status === "done" ? <Check size={14} color="var(--status-success)" /> : <span style={{ color: "var(--status-error)" }}>!</span>}
            </button>;
          })}
        </div>
        <div className="wb-chips">
          <button className="wb-chip" onClick={() => setStep(1)}>切换/增选架构</button>
          <button className="wb-chip" onClick={() => setStep(0)}>新建选题</button>
        </div>
      </div>

      {anyRunning && <div className="wb-batch-progress-list" role="status" aria-live="polite">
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

      {!activeDoc && activeBatchItem && (activeBatchItem.status === "running" || activeBatchItem.status === "queued") && (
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
            <button className="wb-primary" onClick={startBatchGeneration}>重新生成</button>
          </div>
        </div>
      )}

      {activeDoc && report && <>
        {isStudyAbroad && hardSafetyItems.length > 0 && <section className="wb-safety-bar" data-state="alert">
          <div className="wb-safety-summary">
            <span style={{ color: "var(--status-error)", fontWeight: 600 }}>
              违禁词提醒：{hardSafetyItems.flatMap(item => item.matches.length ? item.matches : [item.detail]).join("、")}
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
              <strong>{activeDoc.architectureName}</strong>
              <span className="wb-arch-badge">{activeDocPack.short_name || activeDocPack.display_name} · {activeDocPack.format_label}</span>
            </span>
            <div className="wb-script-head-actions">
              <button type="button" className="wb-script-outline-btn"
                data-active={ruleWorkspaceMode === "annotations"}
                onClick={openAnnotationsMode}>
                批注模式{activeAnnotations.length ? ` (${activeAnnotations.length})` : ""}
              </button>
              <button type="button" className="wb-script-outline-btn"
                data-active={ruleWorkspaceMode === "direct_edit"}
                onClick={openDirectEditMode}>
                微调稿子
              </button>
              <button type="button" className="wb-script-outline-btn" disabled={exporting} onClick={handleExportWord}>
                {exporting ? "导出中…" : "导出 Word"}
              </button>
              <button type="button" className="wb-script-soft-btn" disabled={revising}
                onClick={() => { setRuleWorkspaceMode("normal"); setReviseOpen(prev => !prev); }}>
                {revising ? "修改中…" : "修改此稿"}
              </button>
            </div>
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
            <div className="wb-quick-revise-chips">
              <span>快捷精修：</span>
              {QUICK_REVISE_PRESETS.map(preset => {
                const inst = preset.label === "精简压缩啰嗦句"
                  ? `删掉重复铺垫和原地复读段落，把整篇收紧到 ${activeDocPack.length_policy.target_min_chars}-${activeDocPack.length_policy.target_max_chars} 字高密度口播`
                  : preset.instruction;
                return (
                  <button key={preset.label} type="button" disabled={revising}
                    onClick={() => { setReviseInput(inst); void handleRevise(inst); }}>
                    {preset.label}
                  </button>
                );
              })}
            </div>
            <div className="wb-script-revise-row">
              <input autoFocus value={reviseInput}
                placeholder="输入对本稿的修改意见，例如：把第2段案例精简成2句、语气再干脆一点…"
                onChange={e => setReviseInput(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing) void handleRevise(); }} />
              <button type="button" className="wb-primary" style={{ minHeight: 34 }}
                disabled={!reviseInput.trim() || revising} onClick={() => void handleRevise()}>
                {revising ? "精修中…" : "确认修改"}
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
              <span className="wb-script-save-state" data-dirty={!activeDoc.saved}>
                {activeDoc.saved ? "已保存" : "未保存修改"}
              </span>
            </div>

            <input className="wb-script-title-input" aria-label="文稿标题" value={activeDoc.title}
              placeholder="输入少于 20 字的强钩子标题…"
              onChange={e => updateActiveDoc({ title: e.target.value, saved: false })} />

            <textarea className="wb-script-body-textarea" aria-label="口播稿正文" value={activeDoc.body}
              rows={Math.max(12, Math.min(28, activeDoc.body.split("\n").length + 4))}
              placeholder="直接在此处自由修改口播稿内容…"
              onChange={e => updateActiveDoc({ body: e.target.value, saved: false })} />

            <div className="wb-script-duration">参考时长约 {report.stats.estimatedSeconds} 秒</div>
          </div>}

          {ruleWorkspaceMode === "normal" && <footer className="wb-script-card-foot">
            <div className="wb-script-foot-left">
              <button type="button" className="wb-script-ghost-btn" onClick={handleCopyFull}>
                <Copy size={15} />复制全文
              </button>
              <button type="button" className="wb-script-ghost-btn"
                disabled={activeDoc.title === activeDoc.originalTitle && activeDoc.body === activeDoc.originalBody}
                onClick={handleRestore}>
                <RotateCcw size={15} />恢复版本
              </button>
            </div>
            <button type="button" className="wb-script-save-btn" data-dirty={!activeDoc.saved}
              disabled={saving || !onSaveToHistory || !activeDoc.body.trim()}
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
        extraction={activeExtraction}
        topic={topic || activeDoc.title}
        originalTitle={activeDoc.title}
        originalBody={activeDoc.body}
        annotations={activeAnnotations}
        revisedTitle={directEditTitle}
        revisedBody={directEditBody}
        userNote={directEditNote}
        architectureId={activeDoc.architectureId}
        styleProfileId={styleProfileId}
        targetCountries={countries}
        targetSchools={schoolIds}
        targetAudience={readership}
        apiMode={apiMode}
        isAdmin={isAdmin}
        onUpdateExtraction={setActiveExtraction}
        onClose={() => setActiveExtraction(null)}
        onSubmitted={async () => {
          setRuleWorkspaceMode("normal");
          await onRulesChanged?.();
        }}
        onNotify={onNotify}
      />
    )}
  </section>;
}
