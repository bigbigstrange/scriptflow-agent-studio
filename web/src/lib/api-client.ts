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
type EngineMode = Exclude<ApiMode, "auto">;
type HookId = "A" | "B" | "C";

export interface HealthResponse {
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
export type AuditAction = "generate_script" | "revise_script" | "save_script" | "delete_script" | "export_docx" | "upload_kb";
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
export interface MetaResponse {
  countries: (Omit<Country, "schools"> & { schools: (School & { admissions_urls: string[] })[] })[];
  architectures: { id: string; name: string; best_for: string; stages: string[]; xiaolin_examples: string[] }[];
  hooks: { id: string; name: string; approx_count: number; psychology: string; examples: string[]; template: string; study_abroad_adaptation: string }[];
  bridges: { id: string; name: string; solves_flaw: string; logic: string; examples: string[] }[];
  cases_count: number;
  lead_magnets: { id: string; title: string }[];
  redline_banned_words: string[];
}
interface TopicFields {
  topic: string;
  target_countries?: string[];
  target_schools?: string[];
  target_audience?: string;
  mode?: ApiMode;
}
export interface PrepareHooksPayload extends TopicFields {
  preferred_architecture?: string;
  preferred_hook_id?: string;
  preferred_bridge_id?: string;
}
export interface KBFileItem {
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
export interface GenerateBatchPayload extends TopicFields {
  architecture_ids: string[];
}
export interface BatchGeneratedScript {
  cost_usage?: CostUsage;
  title: string;
  body: string;
  architecture_id: string;
  architecture_name: string;
  conversation_id?: string | null;
  mode_used: EngineMode;
  active_model?: string;
  paragraphs: ScriptParagraph[];
  official_findings: OfficialFinding[];
  critic_report: BackendCriticReport;
}
export interface BatchItemState {
  architecture_id: string;
  architecture_name: string;
  status: "queued" | "running" | "done" | "error";
  stage: string;
  elapsed_seconds: number;
  error?: string | null;
  script?: BatchGeneratedScript | null;
}
export interface BatchJobResponse {
  total_cost_cny?: number;
  total_cost_usd?: number;
  job_id: string;
  topic: string;
  mode_used: EngineMode;
  active_model: string;
  status: "running" | "done" | "error";
  items: BatchItemState[];
}
export interface ReviseScriptPayload {
  title: string;
  body: string;
  instruction: string;
  architecture_id?: string;
  conversation_id?: string | null;
  mode?: ApiMode;
}
export interface ReviseScriptResponse {
  cost_usage?: CostUsage;
  title: string;
  body: string;
  conversation_id?: string | null;
  mode_used: EngineMode;
  paragraphs: ScriptParagraph[];
  critic_report: BackendCriticReport;
}
export interface GenerateScriptPayload extends TopicFields {
  session_id?: string;
  architecture_id?: string;
  selected_hook_option_id: HookId;
  locked_opening_text?: string;
  lock_opening?: boolean;
}
export interface GenerateScriptResponse {
  cost_usage?: CostUsage;
  title: string;
  architecture_id: string;
  architecture_name: string;
  mode_used: EngineMode;
  revision_rounds: number;
  paragraphs: ScriptParagraph[];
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
  costCny?: number | null;
  topic?: string;
  countries?: string[];
  schools?: string[];
  audience?: string;
  currentVersion?: number;
  versions?: { version: number; label: string; createdAt: string; paragraphs: ScriptParagraph[] }[];
  officialFindings?: OfficialFinding[];
  criticScore?: number;
  criticPassed?: boolean;
  modeUsed?: string;
}
interface ExportPayload {
  title: string;
  topic?: string;
  architecture_id?: string;
  paragraphs: ScriptParagraph[];
  official_findings?: OfficialFinding[];
}

async function request(path: string, method = "GET", payload?: unknown) {
  let response: Response;
  try {
    const operatorName = getStoredOperatorName();
    const headers = new Headers();
    if (operatorName) headers.set("X-Operator-Name", encodeURIComponent(operatorName));
    let body: BodyInit | undefined;
    if (payload instanceof FormData) {
      body = payload;
    } else if (payload !== undefined) {
      headers.set("Content-Type", "application/json");
      body = JSON.stringify(payload);
    }
    response = await fetch(API_BASE.replace(/\/$/, "") + path, {
      method, cache: "no-store", credentials: 'same-origin', headers, body,
    });
  } catch {
    throw new Error("无法连接本地引擎，请检查后端是否已启动。");
  }
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detail = Array.isArray(error?.detail)
      ? error.detail.map((item: { loc: string[]; msg: string }) => item.loc.join(".") + " " + item.msg).join("，")
      : error?.detail;
    throw new Error("引擎请求失败（" + response.status + "）" + (detail || response.statusText));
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
export const reviseScript = (payload: ReviseScriptPayload) => json<ReviseScriptResponse>("/api/revise-script", "POST", payload);
export const generateScript = (payload: GenerateScriptPayload) => json<GenerateScriptResponse>("/api/generate", "POST", payload);
export const rewriteParagraph = (payload: RewriteParagraphPayload) => json<RewriteParagraphResponse>("/api/rewrite-paragraph", "POST", payload);
export const checkRedlinesApi = (title: string, body: string) => json<BackendCriticReport>("/api/check-redlines", "POST", { title, body });
export const exportDocxBlob = async (payload: ExportPayload) => (await request("/api/export/docx", "POST", payload)).blob();
export const fetchHistory = () => json<StoredScriptRecordPayload[]>("/api/history");
export const saveHistory = (record: StoredScriptRecordPayload) => json<StoredScriptRecordPayload>("/api/history", "POST", record);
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

export const loginAdmin = (passcode: string) => json<AuthMeResponse>('/api/auth/admin-login', 'POST', { passcode });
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
