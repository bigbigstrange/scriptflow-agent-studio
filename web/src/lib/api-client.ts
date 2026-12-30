import type { Country, HistoryScript, OfficialFinding, School, ScriptParagraph } from "@/data/preview-data";
import type { RedlineReport } from "@/lib/redline-checker";

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "";
export const OPERATOR_NAME_STORAGE_KEY = "study_abroad_operator_name";
export const OPERATOR_SKIPPED_STORAGE_KEY = "study_abroad_operator_skipped";

function readStorage(key: string): string {
  try {
    return typeof window === "undefined" ? "" : window.localStorage.getItem(key) || "";
  } catch {
    return "";
  }
}
function writeStorage(key: string, value: string): void {
  if (typeof window !== "undefined") window.localStorage.setItem(key, value);
}
export function getStoredOperatorName(): string {
  return readStorage(OPERATOR_NAME_STORAGE_KEY);
}
export function setStoredOperatorName(name: string): void {
  writeStorage(OPERATOR_NAME_STORAGE_KEY, name.trim().slice(0, 32));
}
export function hasDismissedOperatorPrompt(): boolean {
  return readStorage(OPERATOR_SKIPPED_STORAGE_KEY) === "1";
}
export function markDismissedOperatorPrompt(): void {
  writeStorage(OPERATOR_SKIPPED_STORAGE_KEY, "1");
}
export type ApiMode = "auto" | "live" | "mock";
export type TrafficMode = "pure_organic" | "organic_soft_hook";
type EngineMode = Exclude<ApiMode, "auto">;
type HookId = "A" | "B" | "C";

export interface HealthResponse {
  team_id?: string;
  account_id?: string;
  membership_version?: string;
  member_login_required?: boolean;
  username?: string;
  authenticated_member?: boolean;
  role?: "admin" | "member";
  is_admin?: boolean;
  client_ip?: string;
  operator_name?: string;
  status: string;
  has_gemini_key: boolean;
  default_mode: EngineMode;
  llm_provider?: string;
  active_model?: string;
  countries_count: number;
  schools_count: number;
  cases_count: number;
}
export interface AuthMeResponse {
  team_id?: string;
  account_id?: string;
  membership_version?: string;
  member_login_required?: boolean;
  username?: string;
  authenticated_member?: boolean;
  role: "admin" | "member";
  is_admin: boolean;
  client_ip: string;
  operator_name: string;
}
export interface MemberAccount {
  role: "admin" | "member";
  id: string;
  username: string;
  display_name: string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}
export interface MemberCreatePayload {
  role?: "admin" | "member";
  username: string;
  display_name?: string;
  password: string;
  enabled?: boolean;
}
export interface MemberUpdatePayload {
  role?: "admin" | "member";
  username?: string;
  display_name?: string;
  password?: string;
  enabled?: boolean;
}
export type AuditAction =
  | "generate_script"
  | "revise_script"
  | "save_script"
  | "delete_script"
  | "export_docx"
  | "upload_kb"
  | "extract_rule"
  | "sandbox_rerun"
  | "publish_rule"
  | "rollback_rule"
  | "save_personal_rule"
  | "disassemble_creator"
  | "publish_style_pack";
export interface AuditLogRecord {
  id: string;
  has_content?: boolean;
  topic?: string;
  script_body?: string;
  timestamp: string;
  date: string;
  month: string;
  role: AuthMeResponse["role"];
  client_ip: string;
  operator_name: string;
  action: AuditAction;
  action_label: string;
  title: string;
  architecture_id: string;
  architecture_name: string;
  elapsed_seconds: number;
  cost_cny: number;
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  thoughts_tokens: number;
  status: string;
  detail: string;
}
export interface AuditSummary {
  today_count: number;
  today_cost_cny: number;
  today_cost_usd: number;
  month_count: number;
  month_cost_cny: number;
  month_cost_usd: number;
  filtered_count: number;
  filtered_cost_cny: number;
  filtered_cost_usd: number;
}
export interface AuditLogsResponse {
  summary: AuditSummary;
  operators: string[];
  records: AuditLogRecord[];
}
export interface StyleProfileMeta {
  id: string;
  name: string;
  description: string;
  rule_count: number;
}
export interface StylePackLengthPolicy {
  min_chars: number;
  target_min_chars: number;
  target_max_chars: number;
  max_chars: number;
  max_sentence_chars: number;
  max_title_chars: number;
}
export interface StylePackArchitectureMeta {
  id: string;
  name: string;
  best_for: string;
  preview_summary: string;
  stages: string[];
  example_title: string;
  example_paragraphs: string[];
}
export interface StylePackTransitionSlotMeta {
  slot_id: string;
  name: string;
  phrases: string[];
}
export interface StylePackPersonaAxes {
  sharpness: number;
  warmth: number;
  authority: number;
  storytelling: number;
}
export interface StylePackMeta {
  pack_id: string;
  display_name: string;
  short_name: string;
  public_persona_label?: string;
  tenant_id: string;
  owner_key?: string;
  visibility?: "personal" | "shared";
  industry_agnostic?: boolean;
  persona_axes?: StylePackPersonaAxes;
  content_goals?: string[];
  kb_doc_relative_path?: string;
  industry_tags: string[];
  archetype: "solo_deep_knowledge" | "short_sharp_pain" | "story_dialogue_reversal" | "structured_carousel_note";
  archetype_label: string;
  format_type: "solo_teleprompter" | "multi_role_script" | "carousel_cards";
  format_label: string;
  notes: string;
  is_default: boolean;
  length_policy: StylePackLengthPolicy;
  forbidden_identity_terms: string[];
  stripped_risk_patterns: string[];
  transition_slots: StylePackTransitionSlotMeta[];
  architectures: StylePackArchitectureMeta[];
}
export interface DynamicNumericLimits {
  max_title_chars_exclusive: number;
  min_body_chars: number;
  max_body_chars: number;
  max_real_cases: number;
}
export interface DynamicBanWordLists {
  written_jargon: string[];
  unexplained_jargon: string[];
  prompt_example_echo: string[];
}
export interface MetaResponse {
  countries: (Omit<Country, "schools"> & { schools: (School & { admissions_urls: string[] })[] })[];
  architectures: { id: string; name: string; best_for: string; stages: string[]; xiaolin_examples: string[] }[];
  default_style_pack_id?: string;
  style_packs?: StylePackMeta[];
  hooks: { id: string; name: string; approx_count: number; psychology: string; examples: string[]; template: string; study_abroad_adaptation: string }[];
  bridges: { id: string; name: string; solves_flaw: string; logic: string; examples: string[] }[];
  cases_count: number;
  lead_magnets: { id: string; title: string }[];
  style_profiles?: StyleProfileMeta[];
  rules_version?: number;
  numeric_limits?: DynamicNumericLimits;
  dynamic_ban_words?: DynamicBanWordLists;
  redline_banned_words: string[];
}
interface TopicFields {
  topic: string;
  target_countries?: string[];
  target_schools?: string[];
  target_audience?: string;
  traffic_mode?: TrafficMode;
  ip_profile_id?: string | null;
  mode?: ApiMode;
}
export interface PrepareHooksPayload extends TopicFields {
  preferred_architecture?: string;
  preferred_hook_id?: string;
  preferred_bridge_id?: string;
  style_pack_id?: string | null;
}
export interface KBFileItem {
  revision: string;
  approval?: Pick<Material, "id" | "status" | "expires" | "version"> | null;
  file_id: string;
  category_id: string;
  name: string;
  relative_path: string;
  subfolder: string;
  extension: string;
  size_bytes: number;
  updated_at: string;
  readable: boolean;
}
export interface KBCategorySummary {
  id: string;
  name: string;
  folder_name: string;
  exists: boolean;
  file_count: number;
  status: "synced" | "pending_import";
  fact_only_isolation: boolean;
  isolation_notice: string;
  subfolders: string[];
  files: KBFileItem[];
}
export interface KBOverview {
  root_dir: string;
  root_exists: boolean;
  total_files: number;
  categories: KBCategorySummary[];
}
export interface KBDocumentPreview extends Pick<KBFileItem, "category_id" | "relative_path" | "name" | "extension" | "size_bytes" | "updated_at"> {
  fact_only_isolation: boolean;
  isolation_notice: string;
  excerpt: string;
  char_count: number;
  truncated: boolean;
}
export interface KBSearchHit {
  category_id: string;
  category_name: string;
  relative_path: string;
  name: string;
  subfolder: string;
  snippet: string;
  fact_only_isolation: boolean;
}
export interface KBReferenceItem {
  category_id: string;
  category_name: string;
  name: string;
  relative_path: string;
  rule_note: string;
}
export interface CostUsage {
  input_tokens: number;
  cached_input_tokens: number;
  output_tokens: number;
  thoughts_tokens: number;
  total_tokens: number;
  cost_usd: number;
  cost_cny: number;
  usd_to_cny_rate: number;
  call_count: number;
  model: string;
  thinking_level: string;
}
export interface PrepareHooksResponse {
  cost_usage?: CostUsage;
  kb_references?: KBReferenceItem[];
  session_id: string;
  mode_used: EngineMode;
  recommended_arch_id: string;
  recommended_arch_name: string;
  routing_rationale: string;
  official_findings: OfficialFinding[];
  conflicts_found: { field_name: string; local_value: unknown; official_live_value: unknown; resolution_rule: string }[];
  hook_options: { option_id: HookId; hook_type_id: string; bridge_type_id: string; opening_3s_text: string;
    bridge_sentence: string; core_conclusion_sentence: string; rationale: string; full_opening_text: string }[];
}
export type HotNewsCategory = string;
export type HotNewsPlatform = "xiaohongshu" | "douyin" | "weibo" | "toutiao" | "zhihu" | "kuaishou" | "web_news" | string;
export interface HotNewsItem {
  id: string;
  platform?: HotNewsPlatform;
  platform_label?: string;
  category: HotNewsCategory;
  category_label: string;
  date: string;
  headline: string;
  source: string;
  hot_value?: string;
  summary: string;
  bridge_angle: string;
  suggested_topic: string;
  target_countries: string[];
  recommended_architecture: string;
}
export interface HotNewsFeed {
  date: string;
  updated_at: string;
  items: HotNewsItem[];
  cached: boolean;
  cost_cny: number;
  source_mode: "live" | "cache" | "empty";
  notice: string;
  platforms_fetched?: string[];
}
export interface HotNewsContext {
  news_id?: string;
  platform?: string;
  platform_label?: string;
  category?: string;
  date?: string;
  headline: string;
  source?: string;
  summary?: string;
  bridge_angle?: string;
}
export interface GenerateBatchPayload extends TopicFields {
  request_id?: string;
  architecture_ids: string[];
  style_profile_id?: string | null;
  style_pack_id?: string | null;
  hot_news_context?: HotNewsContext | null;
}
export interface BatchGeneratedScript {
  cost_usage?: CostUsage;
  title: string;
  body: string;
  architecture_id: string;
  architecture_name: string;
  style_pack_id?: string;
  style_pack_name?: string;
  format_type?: string;
  conversation_id?: string | null;
  mode_used: EngineMode;
  active_model?: string;
  paragraphs: ScriptParagraph[];
  knowledge_sources?: HistoryScript["knowledgeSources"];
  claim_warnings?: HistoryScript["claimWarnings"];
  official_findings: OfficialFinding[];
  critic_report: BackendCriticReport;
}
export interface BatchItemState {
  attempt?: number;
  interrupted?: boolean;
  architecture_id: string;
  architecture_name: string;
  status: "queued" | "running" | "done" | "error";
  stage: string;
  elapsed_seconds: number;
  error?: string | null;
  script?: BatchGeneratedScript | null;
}
export interface BatchJobResponse {
  parameters?: GenerateBatchPayload;
  submitted_at?: string;
  ip_profile_id?: string;
  rules_version?: number;
  total_cost_cny?: number;
  total_cost_usd?: number;
  job_id: string;
  topic: string;
  mode_used: EngineMode;
  active_model: string;
  style_pack_id?: string;
  style_pack_name?: string;
  format_type?: string;
  status: "running" | "done" | "error";
  items: BatchItemState[];
}
export interface ReviseScriptPayload {
  script_id?: string;
  job_id?: string;
  title: string;
  body: string;
  instruction: string;
  architecture_id?: string;
  style_profile_id?: string | null;
  style_pack_id?: string | null;
  ip_profile_id?: string | null;
  conversation_id?: string | null;
  mode?: ApiMode;
}
export interface ReviseScriptResponse {
  cost_usage?: CostUsage;
  title: string;
  body: string;
  style_pack_id?: string;
  style_pack_name?: string;
  format_type?: string;
  conversation_id?: string | null;
  mode_used: EngineMode;
  paragraphs: ScriptParagraph[];
  critic_report: BackendCriticReport;
}
export interface GenerateScriptPayload extends TopicFields {
  session_id?: string;
  architecture_id?: string;
  style_pack_id?: string | null;
  selected_hook_option_id: HookId;
  locked_opening_text?: string;
  lock_opening?: boolean;
}
export interface GenerateScriptResponse {
  cost_usage?: CostUsage;
  title: string;
  architecture_id: string;
  architecture_name: string;
  style_pack_id?: string;
  style_pack_name?: string;
  format_type?: string;
  mode_used: EngineMode;
  revision_rounds: number;
  paragraphs: ScriptParagraph[];
  knowledge_sources?: HistoryScript["knowledgeSources"];
  claim_warnings?: HistoryScript["claimWarnings"];
  official_findings: OfficialFinding[];
  critic_report: BackendCriticReport;
}
export interface RewriteParagraphPayload {
  title: string;
  paragraphs: ScriptParagraph[];
  target_paragraph_id: string;
  instruction: string;
  mode?: ApiMode;
}
export interface RewriteParagraphResponse {
  cost_usage?: CostUsage;
  paragraphs: ScriptParagraph[];
  rewritten_paragraph_id: string;
  mode_used: EngineMode;
  critic_report: BackendCriticReport;
}
const redlineIds = {
  hook_strength: "hook", conclusion_early: "conclusion", emotion_and_metaphor: "rhythm",
  anti_ai_and_conciseness: "style", fact_grounding_and_compliance: "compliance",
} as const;
interface Violation {
  redline_id: keyof typeof redlineIds;
  severity: "VETO" | "WARNING";
  code: string;
  message: string;
  evidence: string;
  fix_suggestion: string;
}
export interface BackendCriticReport {
  overall_score: number;
  passed: boolean;
  veto_count: number;
  warning_count: number;
  scorecards: { redline_id: keyof typeof redlineIds; name: string; passed: boolean; score: number; violations: Violation[] }[];
  metrics: { total_chars: number; sentence_count: number; opening_25_chars: string; first_3_sentences: string[];
    avg_sentence_chars: number; max_sentence_chars: number; long_sentence_count: number; long_sentence_ratio: number;
    ai_banned_hits: string[]; old_script_hits: string[]; xhs_hard_ban_hits: string[]; metaphor_markers_found: string[]; emotional_turn_markers_found: string[] };
  violations: Violation[];
  rewrite_instructions: string[];
}
export interface StoredScriptRecordPayload extends HistoryScript {
  sourceJobId?: string;
  costCny?: number | null;
  topic?: string;
  countries?: string[];
  schools?: string[];
  audience?: string;
  currentVersion?: number;
  versions?: { version: number; label: string; createdAt: string; paragraphs: ScriptParagraph[] }[];
  officialFindings?: OfficialFinding[];
  modeUsed?: string;
  ownerKey?: string;
}
interface ExportPayload {
  script_id?: string;
  job_id?: string;
  title: string;
  topic?: string;
  architecture_id?: string;
  style_pack_id?: string | null;
  paragraphs: ScriptParagraph[];
  official_findings?: OfficialFinding[];
}

let workspaceAccount = "";
let pending = new AbortController();
export function bindAccount(id: string) {
  pending.abort();
  pending = new AbortController();
  workspaceAccount = id;
}
async function request(path: string, method = "GET", payload?: unknown) {
  let response: Response;
  try {

    const headers = new Headers();
    if (workspaceAccount) headers.set("X-Workspace-Account", workspaceAccount);
    let body: BodyInit | undefined;
    if (payload instanceof FormData) {
      body = payload;
    } else if (payload !== undefined) {
      headers.set("Content-Type", "application/json");
      body = JSON.stringify(payload);
    }
    response = await fetch(API_BASE.replace(/\/$/, "") + path, {
      method, cache: "no-store", credentials: 'same-origin', headers, body, signal: pending.signal,
    });
  } catch {
    throw new Error("无法连接本地引擎，请检查后端是否已启动。");
  }
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detail = Array.isArray(error?.detail)
      ? error.detail.map((item: { loc: string[]; msg: string }) => item.loc.join(".") + " " + item.msg).join("，")
      : error?.detail;
    throw new Error(detail ? String(detail) : "请求失败（" + response.status + "）");
  }
  return response;
}
async function json<T>(path: string, method?: string, payload?: unknown): Promise<T> {
  return (await request(path, method, payload)).json();
}
export const fetchHealth = () => json<HealthResponse>("/api/health");
export const fetchAuthMe = () => json<AuthMeResponse>("/api/auth/me");
export function fetchAuditLogs(filters: {
  date_from?: string; date_to?: string; operator?: string; action?: string; limit?: number;
} = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  return json<AuditLogsResponse>("/api/audit/logs" + (params.size ? "?" + params : ""));
}
export const fetchAuditLogDetail = (recordId: string) =>
  json<AuditLogRecord>("/api/audit/logs/" + encodeURIComponent(recordId));
export const fetchMeta = () => json<MetaResponse>("/api/meta");
export const fetchStylePacks = () => json<{ default_pack_id: string; style_packs: StylePackMeta[] }>("/api/style-packs");
export const fetchHotNews = (autoFetch = true) =>
  json<HotNewsFeed>("/api/hot-news?auto_fetch=" + (autoFetch ? "true" : "false"));
export const refreshHotNews = () => json<HotNewsFeed>("/api/hot-news/refresh", "POST");
export const fetchKbCategories = () => json<KBOverview>("/api/kb/categories");
export const syncKb = () => json<KBOverview>("/api/kb/sync", "POST");
export function fetchKbDocument(categoryId: string, relativePath: string) {
  const params = new URLSearchParams({ category_id: categoryId, relative_path: relativePath });
  return json<KBDocumentPreview>("/api/kb/document?" + params);
}
export function uploadKbFile(categoryId: string, subfolder: string, file: File) {
  const form = new FormData();
  form.set("category_id", categoryId);
  form.set("subfolder", subfolder);
  form.set("file", file);
  return json<{ uploaded: KBFileItem; overview: KBOverview }>("/api/kb/upload", "POST", form);
}
export function searchKb(query: string, categoryId?: string) {
  const params = new URLSearchParams({ q: query });
  if (categoryId) params.set("category_id", categoryId);
  return json<{ query: string; hits: KBSearchHit[] }>("/api/kb/search?" + params);
}
export const prepareHooks = (payload: PrepareHooksPayload) => json<PrepareHooksResponse>("/api/prepare-hooks", "POST", payload);
export const startGenerateBatch = (payload: GenerateBatchPayload) => json<BatchJobResponse>("/api/generate-batch", "POST", payload);
export const pollGenerateBatch = (jobId: string) => json<BatchJobResponse>("/api/generate-batch/" + encodeURIComponent(jobId));
export type JobSummary = Omit<BatchJobResponse, "items"> & {
  mine: boolean; owner_id: string; total: number; done: number; interrupted: boolean;
};
export function listJobs(team: boolean, before = "") {
  return json<{ jobs: JobSummary[]; before: string }>("/api/generate-batch?" +
    new URLSearchParams({ team: String(team), before }));
}
export function retryBatchItem(id: string, item: BatchItemState) {
  const query = new URLSearchParams({ architecture_id: item.architecture_id, attempt: String(item.attempt) });
  return json<BatchJobResponse>("/api/generate-batch/" + encodeURIComponent(id) + "/retry?" + query, "POST");
}
export const reviseScript = (payload: ReviseScriptPayload) => json<ReviseScriptResponse>("/api/revise-script", "POST", payload);
export const generateScript = (payload: GenerateScriptPayload) => json<GenerateScriptResponse>("/api/generate", "POST", payload);
export const rewriteParagraph = (payload: RewriteParagraphPayload) => json<RewriteParagraphResponse>("/api/rewrite-paragraph", "POST", payload);
export const checkRedlinesApi = (title: string, body: string, style_pack_id?: string) =>
  json<BackendCriticReport>("/api/check-redlines", "POST", { title, body, style_pack_id });
export const exportDocxBlob = async (payload: ExportPayload) => (await request("/api/export/docx", "POST", payload)).blob();
export const fetchHistoryDetail = (id: string) => json<StoredScriptRecordPayload>("/api/history/" + encodeURIComponent(id));
export const fetchHistory = () => json<StoredScriptRecordPayload[]>("/api/history");
export const saveHistory = ({ sourceJobId, ...record }: StoredScriptRecordPayload) =>
  json<StoredScriptRecordPayload>("/api/history" + (sourceJobId ? "?job_id=" + encodeURIComponent(sourceJobId) : ""), "POST", record);
export const fetchMarkdown = async (id: string) =>
  (await request("/api/history/" + encodeURIComponent(id) + "/markdown")).blob();
export const deleteHistory = (id: string) => json<{ deleted: boolean }>("/api/history/" + encodeURIComponent(id), "DELETE");

export function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function createClientId(): string {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return uuid;

  if (globalThis.crypto?.getRandomValues) {
    const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
    return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
  }
  return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // The browser may deny clipboard access even when the API is present.
  }

  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.readOnly = true;
  textarea.style.cssText = "position: fixed; opacity: 0; left: -9999px";
  try {
    document.body.appendChild(textarea);
    textarea.select();
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    textarea.remove();
  }
}

export function mapBackendCriticToRedlineReport(report: BackendCriticReport, text: string, title = ""): RedlineReport {
  const charCount = report.metrics.total_chars ?? Array.from(text.replace(/\s/g, "")).length;
  const titleCharCount = Array.from(title.replace(/\s/g, "")).length;
  return {
    overallScore: report.overall_score, passed: report.passed, vetoCount: report.veto_count,
    stats: { charCount, titleCharCount, estimatedSeconds: Math.ceil(charCount / 4),
      longSentenceCount: report.metrics.long_sentence_count, longSentenceRatio: report.metrics.long_sentence_ratio },
    items: report.scorecards.map(card => ({
      id: redlineIds[card.redline_id], name: card.name,
      status: card.violations.some(v => v.severity === "VETO") ? "veto" : card.violations.length || !card.passed ? "warn" : "pass",
      detail: card.violations.map(v => [v.message, v.fix_suggestion].filter(Boolean).join(" ")).join("；") || "通过",
      matches: [...new Set(card.violations.map(v => v.evidence).filter(Boolean))],
    })),
  };
}

export type RuleOpType =
  | "add_ban_words"
  | "remove_ban_words"
  | "update_limit"
  | "upsert_l1_rule"
  | "merge_l1_rules"
  | "delete_l1_rule"
  | "upsert_l2_rule"
  | "delete_l2_rule"
  | "upsert_l3_rule"
  | "delete_l3_rule";
export type RuleScope = "zero_token" | "l1" | "l2" | "l3";
export type BanListName = "written_jargon" | "unexplained_jargon" | "prompt_example_echo";
export type RuleSourceMode = "annotations" | "direct_edit";

export interface ScriptAnnotation {
  id: string;
  target_scope: "title" | "body";
  start_offset: number;
  end_offset: number;
  selected_text: string;
  comment: string;
  author_name: string;
  created_at: string;
}
export interface DiffHunk {
  scope: "title" | "body";
  change_type: "replace" | "delete" | "insert";
  before: string;
  after: string;
}
export interface AgentTraceStep {
  step: number;
  tool_name: string;
  valid?: boolean | null;
  summary: string;
  overflow_rules: number;
  overflow_chars: number;
  elapsed_seconds: number;
}
export interface RuleOperation {
  op_type: RuleOpType;
  target_scope: RuleScope;
  ban_list_name?: BanListName | null;
  limit_key?: keyof DynamicNumericLimits | null;
  target_profile_id?: string | null;
  target_rule_ids?: string[];
  tags?: string[];
  category?: string;
  new_text?: string;
  new_words?: string[];
  new_limit_value?: number | null;
  rationale?: string;
}
export interface RuleConflictReport {
  has_conflict: boolean;
  conflicting_rule_ids: string[];
  conflict_explanation: string;
  resolution_note: string;
  projected_l1_count: number;
  projected_l1_chars: number;
  exceeds_l1_budget: boolean;
}
export interface RuleBudgetSummary {
  active_version: number;
  l1_count: number;
  l1_total_stored: number;
  l1_max_count: number;
  l1_chars: number;
  l1_max_chars: number;
  zero_token_ban_words_count: number;
  l2_profiles_count: number;
  l3_count: number;
  l3_max_count: number;
  l3_chars: number;
  l3_max_chars: number;
}
export interface L1GlobalRule {
  id: string;
  category: string;
  text: string;
  tags: string[];
  enabled: boolean;
  updated_at: string;
}
export interface L2StyleProfile {
  id: string;
  name: string;
  description: string;
  rules: { id: string; text: string; enabled: boolean }[];
}
export interface L3PersonalRule {
  id: string;
  text: string;
  enabled: boolean;
  updated_at: string;
}
export interface ActiveRulesResponse {
  active_version: number;
  updated_at: string;
  updated_by: string;
  numeric_limits: DynamicNumericLimits;
  ban_word_lists: DynamicBanWordLists;
  l1_global_rules: L1GlobalRule[];
  l2_style_profiles: L2StyleProfile[];
  l3_personal_rules: L3PersonalRule[];
  budget: RuleBudgetSummary;
  pending_proposals_count: number;
}
export interface SandboxComparisonResult {
  title: string;
  body: string;
  critic_passed: boolean;
  critic_score: number;
  veto_count: number;
  warning_count: number;
  violations: string[];
  cost_cny: number;
  cost_usage?: CostUsage;
}
export interface RuleExtractPayload {
  job_id?: string;
  script_id?: string;
  ip_profile_id?: string;
  source_mode: RuleSourceMode;
  topic: string;
  original_title: string;
  original_body: string;
  annotations?: ScriptAnnotation[];
  revised_title?: string;
  revised_body?: string;
  user_note?: string;
  refinement_note?: string;
  previous_sandbox_result?: SandboxComparisonResult | null;
  architecture_id?: string;
  style_profile_id?: string | null;
  style_pack_id?: string | null;
  mode?: ApiMode;
}
export interface RuleExtractionResult {
  source_mode: RuleSourceMode;
  assistant_reply: string;
  diagnosis_points: string[];
  summary: string;
  recommended_scope: RuleScope | "single_edit_only";
  operations: RuleOperation[];
  conflict_report: RuleConflictReport;
  diff_hunks: DiffHunk[];
  agent_trace: AgentTraceStep[];
  self_healed: boolean;
  needs_sandbox_verification: boolean;
  budget_before: RuleBudgetSummary;
  budget_after: RuleBudgetSummary;
  can_auto_apply_preview: boolean;
  preview_error: string;
  cost_usage?: CostUsage;
  model_used: string;
}
export interface RuleSandboxRerunPayload {
  job_id?: string;
  script_id?: string;
  ip_profile_id?: string;
  topic: string;
  target_countries?: string[];
  target_schools?: string[];
  target_audience?: string;
  architecture_id?: string;
  style_profile_id?: string | null;
  style_pack_id?: string | null;
  operations: RuleOperation[];
  mode?: ApiMode;
}
export interface RuleProposalRecord {
  proposal_id: string;
  status: "draft" | "pending_approval" | "approved" | "rejected";
  source_mode: RuleSourceMode;
  proposer_name: string;
  proposer_username: string;
  created_at: string;
  updated_at: string;
  reviewed_by: string;
  review_note: string;
  source_topic: string;
  original_title: string;
  original_body: string;
  annotations: ScriptAnnotation[];
  revised_title: string;
  revised_body: string;
  diff_hunks: DiffHunk[];
  user_note: string;
  summary: string;
  operations: RuleOperation[];
  conflict_report: RuleConflictReport;
  agent_trace: AgentTraceStep[];
  sandbox_result?: SandboxComparisonResult | null;
}
export interface RuleProposalSubmitPayload {
  architecture_id?: string;
  style_pack_id?: string;
  job_id?: string;
  script_id?: string;
  ip_profile_id?: string;
  source_mode: RuleSourceMode;
  source_topic: string;
  original_title: string;
  original_body: string;
  annotations?: ScriptAnnotation[];
  revised_title?: string;
  revised_body?: string;
  diff_hunks?: DiffHunk[];
  user_note?: string;
  summary: string;
  operations: RuleOperation[];
  conflict_report: RuleConflictReport;
  agent_trace?: AgentTraceStep[];
  sandbox_result?: SandboxComparisonResult | null;
  publish_immediately?: boolean;
}
export interface RuleVersionItem {
  version: number;
  created_at: string;
  operator_name: string;
  summary: string;
  l1_count: number;
  ban_words_count: number;
}

export const switchToMember = () => json<AuthMeResponse>('/api/auth/switch-member', 'POST');
export const loginMember = (username: string, password: string) =>
  json<AuthMeResponse>("/api/auth/member-login", "POST", { username, password });
export const fetchAdminMembers = () => json<{ members: MemberAccount[] }>("/api/admin/members");
export const createAdminMember = (payload: MemberCreatePayload) =>
  json<MemberAccount>("/api/admin/members", "POST", payload);
export const updateAdminMember = (accountId: string, payload: MemberUpdatePayload) =>
  json<MemberAccount>("/api/admin/members/" + encodeURIComponent(accountId), "PUT", payload);
export const deleteAdminMember = (accountId: string) =>
  json<{ deleted: boolean; id: string }>("/api/admin/members/" + encodeURIComponent(accountId), "DELETE");

export const fetchActiveRules = () => json<ActiveRulesResponse>("/api/rules/active");
export const extractRuleProposal = (payload: RuleExtractPayload) =>
  json<RuleExtractionResult>("/api/rule-agent/extract", "POST", payload);
export const sandboxRerunRuleAgent = (payload: RuleSandboxRerunPayload) =>
  json<{ sandbox_result: SandboxComparisonResult; budget_preview: RuleBudgetSummary; mode_used: EngineMode }>(
    "/api/rule-agent/sandbox-rerun", "POST", payload
  );
export const submitRuleProposal = (payload: RuleProposalSubmitPayload) =>
  json<{ applied_directly: boolean; scope?: string; active_version?: number; proposal?: RuleProposalRecord; budget?: RuleBudgetSummary }>(
    "/api/rule-agent/proposals", "POST", payload
  );
export const fetchRuleProposals = (status?: string) =>
  json<{ proposals: RuleProposalRecord[] }>("/api/rules/proposals" + (status ? "?status=" + encodeURIComponent(status) : ""));
export const approveRuleProposal = (proposalId: string, note = "") =>
  json<{ proposal: RuleProposalRecord; active_version: number; budget: RuleBudgetSummary }>(
    "/api/rules/proposals/" + encodeURIComponent(proposalId) + "/approve", "POST", { note }
  );
export const rejectRuleProposal = (proposalId: string, note = "") =>
  json<{ proposal: RuleProposalRecord }>(
    "/api/rules/proposals/" + encodeURIComponent(proposalId) + "/reject", "POST", { note }
  );
export const fetchRuleVersions = () =>
  json<{ active_version: number; versions: RuleVersionItem[] }>("/api/rules/versions");
export const rollbackRuleVersion = (version: number) =>
  json<{ active_version: number; rolled_back_to: number; budget: RuleBudgetSummary }>(
    "/api/rules/rollback/" + version, "POST"
  );
export const toggleL1Rule = (ruleId: string, enabled: boolean) =>
  json<{ active_version: number; budget: RuleBudgetSummary }>(
    "/api/rules/l1/" + encodeURIComponent(ruleId), "PATCH", { enabled }
  );
export const deleteL1Rule = (ruleId: string) =>
  json<{ active_version: number; budget: RuleBudgetSummary }>(
    "/api/rules/l1/" + encodeURIComponent(ruleId), "DELETE"
  );
export interface MemberRuleBudget {
  rule_count: number;
  max_rule_count: number;
  rule_chars: number;
  max_rule_chars: number;
  ban_words_count: number;
}
export interface MyRulesResponse {
  operator_key: string;
  display_name: string;
  updated_at: string;
  rules: L1GlobalRule[];
  ban_word_lists: DynamicBanWordLists;
  budget: MemberRuleBudget;
  recent_records: RuleProposalRecord[];
}
export interface AdminMemberRuleSpace {
  operator_key: string;
  display_name: string;
  updated_at: string;
  rules: L1GlobalRule[];
  ban_word_lists: DynamicBanWordLists;
  budget: MemberRuleBudget;
}

export const removeBanWord = (list_name: BanListName, word: string) =>
  json<{ active_version: number; budget: RuleBudgetSummary }>("/api/rules/ban-words", "DELETE", { list_name, word });

const myRulesPath = (ip: string, suffix = "") =>
  "/api/rules/my" + suffix + "?ip_profile_id=" + encodeURIComponent(ip);
export const fetchMyRules = (ip = "general_creator") => json<MyRulesResponse>(myRulesPath(ip));
export const toggleMyRule = (ruleId: string, enabled: boolean, ip: string) =>
  json<{ ok: boolean; budget: MemberRuleBudget }>(myRulesPath(ip, "/" + encodeURIComponent(ruleId)), "PATCH", { enabled });
export const deleteMyRule = (ruleId: string, ip: string) =>
  json<{ ok: boolean; budget: MemberRuleBudget }>(myRulesPath(ip, "/" + encodeURIComponent(ruleId)), "DELETE");
export const removeMyBanWord = (list_name: BanListName, word: string, ip: string) =>
  json<{ ok: boolean; budget: MemberRuleBudget }>(myRulesPath(ip, "/ban-words"), "DELETE", { list_name, word });

export const fetchAdminMemberRules = () => json<{ members: AdminMemberRuleSpace[] }>("/api/rules/admin/members");
export const toggleAdminMemberRule = (operatorKey: string, ruleId: string, enabled: boolean) =>
  json<{ ok: boolean }>(
    "/api/rules/admin/members/" + encodeURIComponent(operatorKey) + "/rules/" + encodeURIComponent(ruleId),
    "PATCH",
    { enabled },
  );
export const deleteAdminMemberRule = (operatorKey: string, ruleId: string) =>
  json<{ ok: boolean }>(
    "/api/rules/admin/members/" + encodeURIComponent(operatorKey) + "/rules/" + encodeURIComponent(ruleId),
    "DELETE",
  );
export const removeAdminMemberBanWord = (operatorKey: string, list_name: BanListName, word: string) =>
  json<{ ok: boolean }>(
    "/api/rules/admin/members/" + encodeURIComponent(operatorKey) + "/ban-words",
    "DELETE",
    { list_name, word },
  );
export const promoteAdminMemberRule = (operatorKey: string, ruleId: string) =>
  json<{ ok: boolean; active_version: number; budget: RuleBudgetSummary }>(
    "/api/rules/admin/members/" + encodeURIComponent(operatorKey) + "/rules/" + encodeURIComponent(ruleId) + "/promote",
    "POST",
  );

export interface DisassemblyFilteredSample {
  note_id: string;
  title: string;
  reason: string;
}
export interface DisassemblyRiskFinding {
  pattern_label: string;
  matched_text: string;
  sample_title: string;
}
export interface DisassemblySelectedSample {
  note_id: string;
  title: string;
  like_count: number;
  collect_count: number;
  char_count: number;
  note_url: string;
}
export interface DisassemblyCheckupReport {
  creator_nickname: string;
  platform: string;
  skill_source_loaded?: boolean;
  sample_total: number;
  sample_selected: number;
  sample_filtered_out: number;
  transcribed_count: number;
  asr_cache_hits: number;
  collection_meta?: Record<string, unknown>;
  traffic_type_breakdown?: Record<string, number>;
  selected_samples?: DisassemblySelectedSample[];
  filtered_samples: DisassemblyFilteredSample[];
  median_chars: number;
  p25_chars: number;
  p75_chars: number;
  avg_sentence_chars: number;
  recommended_archetype: StylePackMeta["archetype"];
  recommended_archetype_label: string;
  recommended_format_type: StylePackMeta["format_type"];
  recommended_format_label: string;
  archetype_scores: Record<string, number>;
  diagnosis_reasons: string[];
  suggested_forbidden_terms: string[];
  stripped_risk_findings: DisassemblyRiskFinding[];
  validation_errors: string[];
  validation_warnings: string[];
}
export interface DisassemblyDraftStylePack {
  manifest: {
    pack_id: string;
    display_name: string;
    public_persona_label?: string;
    owner_key?: string;
    visibility?: "personal" | "shared";
    persona_axes?: StylePackPersonaAxes;
    content_goals?: string[];
    archetype: StylePackMeta["archetype"];
    format_type: StylePackMeta["format_type"];
    notes: string;
    forbidden_identity_terms: string[];
    stripped_risk_patterns: string[];
    length_policy: StylePackLengthPolicy;
  };
  patterns: {
    hooks?: { id: string; name: string; psychology: string; template: string; adaptation_hint: string }[];
    bridges?: { id: string; name: string; solves_flaw: string; logic: string }[];
    architectures: {
      id: string;
      name: string;
      best_for: string;
      preview_summary: string;
      stages: string[];
    }[];
    rhythm_valves?: { id: string; name: string; mechanism: string; triggers_or_phrases: string[] }[];
  };
  oral_bank?: {
    transition_slots?: { slot_id: string; name: string; purpose: string; phrases: string[] }[];
    written_to_oral_pairs?: { before: string; after: string }[];
  };
  golden_anchors?: {
    anchors?: { anchor_id: string; title: string; architecture_id: string; body: string }[];
  };
}
export interface DisassemblyJobRecord {
  job_id: string;
  created_at: string;
  updated_at: string;
  created_by: string;
  owner_key?: string;
  visibility?: "personal" | "shared";
  source_adapter: string;
  mode_used: string;
  status: "queued" | "collecting" | "transcribing" | "diagnosing" | "extracting" | "awaiting_confirmation" | "published" | "error";
  stage: string;
  progress_percent: number;
  creator_nickname: string;
  profile_url: string;
  requested_limit?: number;
  sort_by?: "likes" | "engagement";
  preferred_format_type: StylePackMeta["format_type"];
  error?: string | null;
  checkup?: DisassemblyCheckupReport | null;
  draft_pack?: DisassemblyDraftStylePack | null;
  published_pack_id?: string | null;
  published_handbook_path?: string | null;
  published_at?: string | null;
}
export interface CreatorHandbookSummary {
  pack_id: string;
  display_name: string;
  public_persona_label: string;
  archetype_label: string;
  owner_key: string;
  visibility: "personal" | "shared";
  relative_path: string;
  updated_at: string;
  size_bytes: number;
}
export interface CreatorHandbookDetail {
  pack_id: string;
  display_name: string;
  public_persona_label: string;
  visibility: "personal" | "shared";
  owner_key: string;
  relative_path: string;
  markdown: string;
}

export interface IndustryPreset {
  id: string;
  label: string;
  default_audience: string;
  placeholder: string;
  sample_topics: string[];
}
export interface IPProfile {
  access_version?: number;
  allowed_account_ids?: string[];
  can_use?: boolean;
  can_edit?: boolean;
  profile_id: string;
  owner_key: string;
  is_builtin: boolean;
  name: string;
  industry: string;
  industry_label: string;
  persona_name: string;
  persona_bio: string;
  target_audience: string;
  business_scope: string;
  tone_notes: string;
  forbidden_terms: string[];
  knowledge_notes: string;
  trusted_domains: string[];
  default_traffic_mode: TrafficMode;
  created_at: string;
  updated_at: string;
}
export const fetchIpProfiles = () =>
  json<{ profiles: IPProfile[]; industries: IndustryPreset[] }>("/api/ip-profiles");
export const createIpProfile = (payload: {
  name: string;
  industry: string;
  industry_label?: string;
  persona_name?: string;
  persona_bio?: string;
  target_audience?: string;
  business_scope?: string;
  tone_notes?: string;
  forbidden_terms?: string[];
  knowledge_notes?: string;
  trusted_domains?: string[];
  default_traffic_mode?: TrafficMode;
}) => json<{ profile: IPProfile }>("/api/ip-profiles", "POST", payload);
export const updateIpProfile = (
  profileId: string,
  payload: Partial<{
    name: string;
    industry: string;
    industry_label: string;
    persona_name: string;
    persona_bio: string;
    target_audience: string;
    business_scope: string;
    tone_notes: string;
    forbidden_terms: string[];
    knowledge_notes: string;
    trusted_domains: string[];
    default_traffic_mode: TrafficMode;
  }>,
) => json<{ profile: IPProfile }>("/api/ip-profiles/" + encodeURIComponent(profileId), "PATCH", payload);
export const deleteIpProfile = (profileId: string) =>
  json<{ deleted: boolean; profile_id: string }>("/api/ip-profiles/" + encodeURIComponent(profileId), "DELETE");

export const fetchDisassemblyJobs = () =>
  json<{
    jobs: DisassemblyJobRecord[];
    asr_queue: { max_workers: number; pending_tasks: number; cache_dir: string; cached_transcripts: number };
    socialdatax_configured: boolean;
  }>("/api/disassembly/jobs");
export const pollDisassemblyJob = (jobId: string) =>
  json<DisassemblyJobRecord>("/api/disassembly/jobs/" + encodeURIComponent(jobId));
export const startDisassemblyFromUrl = (payload: {
  profile_url: string;
  limit?: number;
  sort_by?: "likes" | "engagement";
  creator_nickname?: string;
  visibility?: "personal" | "shared";
  mode?: ApiMode;
}) => json<DisassemblyJobRecord>("/api/disassembly/jobs/from-url", "POST", payload);
export const publishDisassemblyJob = (
  jobId: string,
  overrides: {
    pack_id?: string;
    display_name?: string;
    public_persona_label?: string;
    archetype?: StylePackMeta["archetype"];
    visibility?: "personal" | "shared";
    notes?: string;
    forbidden_identity_terms?: string[];
    selected_architecture_ids?: string[];
    content_goals?: string[];
    overwrite?: boolean;
  },
) =>
  json<{ job: DisassemblyJobRecord; style_pack: StylePackMeta; handbook_path?: string; style_packs: StylePackMeta[] }>(
    "/api/disassembly/jobs/" + encodeURIComponent(jobId) + "/publish",
    "POST",
    overrides,
  );
export const deleteDisassemblyJob = (jobId: string) =>
  json<{ deleted: boolean; job_id: string }>("/api/disassembly/jobs/" + encodeURIComponent(jobId), "DELETE");
export const deleteStylePack = (packId: string) =>
  json<{ deleted: boolean; pack_id: string; style_packs: StylePackMeta[] }>(
    "/api/style-packs/" + encodeURIComponent(packId),
    "DELETE",
  );
export const fetchCreatorHandbooks = () =>
  json<{ handbooks: CreatorHandbookSummary[] }>("/api/disassembly/handbooks");
export const readCreatorHandbook = (packId: string) =>
  json<CreatorHandbookDetail>("/api/disassembly/handbooks/" + encodeURIComponent(packId));

export type MaterialDecision = "approved" | "rejected" | "revoked";
export interface ReviewFields {
  company_wide?: boolean;
  source_label?: string;
  version: number;
  snippet?: string;
  permission?: string;
  redacted?: boolean;
  expires?: string | null;
  account_ids?: string[];
  ip_ids?: string[];
  note?: string;
}
export interface Material extends ReviewFields {
  file_id?: string;
  revision?: string;
  manual?: boolean;
  id: string;
  original: string;
  title?: string;
  owner: string;
  status: "pending" | MaterialDecision;
  submitted_at?: string;
  reviews?: (ReviewFields & { status: MaterialDecision; at: string; reviewer: string; self_review: boolean })[];
}
export const fetchMaterials = () => json<Material[]>("/api/materials");
export const fetchReviewPolicy = () => json<{ allow_self: boolean }>("/api/materials/policy");
export const submitMaterial = (title: string, original: string) =>
  json<Material>("/api/materials", "POST", { title, original });
export const reviewMaterial = (id: string, decision: ReviewFields & { status: MaterialDecision }) =>
  json<Material>("/api/materials/" + encodeURIComponent(id) + "/review", "PUT", decision);
export const grantIp = (ip: IPProfile, ids: string[]) =>
  json<IPProfile>("/api/ip-profiles/" + encodeURIComponent(ip.profile_id) + "/grants?version=" + ip.access_version, "PUT", ids);
export const searchEvidence = (ip: string, query: string) =>
  json<{ relative_path: string; snippet: string }[]>("/api/materials/search?" + new URLSearchParams({ ip_id: ip, q: query }));

export type LegacyBinding = { owner_id: string; ip_id: string; pack_id: string; source: string };
export type LegacyItem = {
  id: string; title: string; kind: "script" | "pack" | "archive";
  assignment: (LegacyBinding & { at: string; done: boolean; reviewer: string }) | null;
};
export const fetchLegacy = () => json<{ manager: boolean; entries: LegacyItem[] }>("/api/legacy");
export const previewLegacy = (id: string) => json<{ payload: {
  paragraphs?: { text: string }[]; handbook?: string; jobs?: unknown[]; stylePackName?: string;
} }>("/api/legacy/" + encodeURIComponent(id));
export const claimLegacy = (id: string, binding: LegacyBinding) =>
  json("/api/legacy/" + encodeURIComponent(id) + "/claim", "POST", { ...binding, confirmed: true });

export const submitKbFile = (file: KBFileItem, excerpt: string) =>
  json<Material>("/api/kb/submit", "POST", { file_id: file.file_id, revision: file.revision, excerpt,
    rejected_version: file.approval?.status === "rejected" ? file.approval.version : null });
export const downloadKbFile = async (file: KBFileItem) =>
  (await request("/api/kb/download?" + new URLSearchParams({ file_id: file.file_id, revision: file.revision }))).blob();
export const fetchPendingCounts = () => json<{ pending: number; unclaimed: number }>("/api/materials/counts");
export const shareCompany = (keys: string[], source: string) =>
  json<{ added: number }>("/api/legacy/company", "POST", { keys, source, confirmed: true });

// ---------- 企业知识库 V2 API ----------

export type KBV2AssetKind = "官方与行业" | "企业与产品" | "专业经验" | "真实案例" | "客户痛点" | "表达素材";
export type KBV2CardStatus = "active" | "verify" | "review" | "quarantined" | "disabled";
export type KBV2Volatility = "high" | "medium" | "low";
export type KBV2ProcessingMode = "cloud_flash" | "local_ollama";

export interface KBV2Policy {
  version: number;
  enabled_kinds: KBV2AssetKind[];
  permission: string;
  processing_mode: KBV2ProcessingMode;
  auto_anonymize_cases: boolean;
  updated_by: string;
  updated_at: string;
}

export interface KBV2SearchBudget {
  daily_limit: number;
  monthly_limit: number;
  today_used: number;
  month_used: number;
  cache_hits_month: number;
  direct_fetch_hits_month: number;
  degraded: boolean;
}

export interface KBV2FileRecord {
  file_id: string;
  team_id: string;
  category_id: string;
  name: string;
  relative_path: string;
  extension: string;
  revision: string;
  size_bytes: number;
  status: "unprocessed" | "processing" | "ready" | "failed";
  processing_mode: KBV2ProcessingMode;
  industry: string;
  block_count: number;
  card_count: number;
  active_count: number;
  verify_count: number;
  review_count: number;
  quarantined_count: number;
  error: string;
  hint_kind: string;
  updated_at: string;
}

export interface KBV2Card {
  card_id: string;
  team_id: string;
  file_id: string;
  file_revision: string;
  source_label: string;
  kind: KBV2AssetKind;
  status: KBV2CardStatus;
  title: string;
  content: string;
  structured: Record<string, unknown>;
  industry: string;
  market: string;
  section_path: string;
  location: string;
  raw_excerpt: string;
  confidence: "high" | "medium" | "low";
  rationale: string;
  reason: string;
  anonymized: boolean;
  case_ownership: string;
  company_wide: boolean;
  allowed_ip_ids: string[];
  tags: string[];
  official_source_id: string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface KBV2OfficialSource {
  source_id: string;
  team_id: string;
  url: string;
  domain: string;
  title: string;
  industry: string;
  subjects: string[];
  keywords: string[];
  required_terms: string[];
  region: string;
  edition: string;
  volatility: KBV2Volatility;
  core_fact: string;
  certainty: string;
  preconditions: string;
  forbidden_extrapolation: string;
  excerpt: string;
  status: "valid" | "changed" | "error" | "revoked" | "pending";
  last_error: string;
  checked_at: string;
  updated_at: string;
  version: number;
}

export interface KBV2CandidateUrl {
  url: string;
  domain: string;
  location: string;
  section_path: string;
  file_id: string;
  file_name: string;
}

export interface KBV2Stats {
  by_kind: Record<string, { total: number; active: number; verify: number; review: number; quarantined: number; disabled: number }>;
  by_status: { total: number; active: number; verify: number; review: number; quarantined: number; disabled: number };
  official_valid_count: number;
  tracked_files: number;
}

export interface KBV2Dashboard {
  policy: KBV2Policy;
  stats: KBV2Stats;
  search_budget: KBV2SearchBudget;
  files: KBV2FileRecord[];
  candidate_urls: KBV2CandidateUrl[];
  official_sources: KBV2OfficialSource[];
  supported_extensions: string[];
}

export const verifyKbV2Card = (cardId: string, url = "") =>
  json<{
    card: KBV2Card;
    official_source: KBV2OfficialSource | null;
    method: string;
    search_used: number;
    message: string;
    stats: KBV2Stats;
    search_budget: KBV2SearchBudget;
  }>("/api/kb/v2/cards/" + encodeURIComponent(cardId) + "/verify", "POST", { url });

export const verifyKbV2CardsBatch = (cardIds: string[]) =>
  json<{
    verified: number;
    failed: { card_id: string; error: string }[];
    stats: KBV2Stats;
    search_budget: KBV2SearchBudget;
  }>("/api/kb/v2/cards/verify-batch", "POST", { card_ids: cardIds });

export const enableKbV2CardsBatch = (cardIds: string[]) =>
  json<{
    enabled: number;
    stats: KBV2Stats;
  }>("/api/kb/v2/cards/enable-batch", "POST", { card_ids: cardIds });

export const fetchKbV2Dashboard = () => json<KBV2Dashboard>("/api/kb/v2/dashboard");

export const fetchKbV2Cards = (params: {
  kind?: string;
  status?: string;
  file_id?: string;
  industry?: string;
  q?: string;
  limit?: number;
}) => {
  const qs = new URLSearchParams();
  if (params.kind) qs.set("kind", params.kind);
  if (params.status) qs.set("status", params.status);
  if (params.file_id) qs.set("file_id", params.file_id);
  if (params.industry) qs.set("industry", params.industry);
  if (params.q) qs.set("q", params.q);
  if (params.limit) qs.set("limit", String(params.limit));
  return json<{ cards: KBV2Card[]; total: number }>("/api/kb/v2/cards?" + qs.toString());
};

export const updateKbV2Card = (cardId: string, patch: Partial<{
  kind: KBV2AssetKind;
  status: KBV2CardStatus;
  title: string;
  content: string;
  industry: string;
  market: string;
  tags: string[];
  company_wide: boolean;
  source_label: string;
}>) => json<{ card: KBV2Card; stats: KBV2Stats }>("/api/kb/v2/cards/" + encodeURIComponent(cardId), "PUT", patch);

export const mergeKbV2Cards = (cardIds: string[]) =>
  json<{ card: KBV2Card; stats: KBV2Stats }>("/api/kb/v2/cards/merge", "POST", { card_ids: cardIds });

export const processKbV2Files = (fileIds: string[], opts?: { hint_kind?: string; processing_mode?: KBV2ProcessingMode; sync?: boolean }) =>
  json<{ mode: string; queued?: number; cards?: KBV2Card[]; stats?: KBV2Stats }>("/api/kb/v2/files/process", "POST", {
    file_ids: fileIds,
    hint_kind: opts?.hint_kind ?? "",
    processing_mode: opts?.processing_mode ?? null,
    sync: opts?.sync ?? false,
  });

export const disableKbV2File = (fileId: string) =>
  json<{ disabled: number; stats: KBV2Stats }>("/api/kb/v2/files/disable", "POST", { file_id: fileId });

export const updateKbV2Policy = (body: {
  enabled_kinds: KBV2AssetKind[];
  permission: string;
  processing_mode: KBV2ProcessingMode;
  auto_anonymize_cases: boolean;
  confirmed: true;
}) => json<{ policy: KBV2Policy; disabled_cards: number; stats: KBV2Stats }>("/api/kb/v2/policy", "PUT", body);

export const updateKbV2SearchBudget = (dailyLimit: number, monthlyLimit: number) =>
  json<{ search_budget: KBV2SearchBudget }>("/api/kb/v2/search-budget", "PUT", {
    daily_limit: dailyLimit,
    monthly_limit: monthlyLimit,
  });

export const registerKbV2Official = (url: string, hintFocus = "", volatility?: KBV2Volatility) =>
  json<{ source: KBV2OfficialSource; stats: KBV2Stats }>("/api/kb/v2/official/register", "POST", {
    url,
    hint_focus: hintFocus,
    volatility: volatility ?? null,
  });

export const refreshKbV2Official = (sourceId: string) =>
  json<{ source: KBV2OfficialSource; outcome: string; stats: KBV2Stats }>(
    "/api/kb/v2/official/" + encodeURIComponent(sourceId) + "/refresh",
    "POST",
  );

export const revokeKbV2Official = (sourceId: string) =>
  json<{ source: KBV2OfficialSource; stats: KBV2Stats }>(
    "/api/kb/v2/official/" + encodeURIComponent(sourceId),
    "DELETE",
  );
