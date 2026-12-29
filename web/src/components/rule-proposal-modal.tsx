"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle, CheckCircle2, FlaskConical, Loader2, RefreshCw, Sparkles, X,
} from "lucide-react";
import {
  extractRuleProposal, sandboxRerunRuleAgent, submitRuleProposal,
  type ApiMode, type RuleExtractionResult, type RuleOperation, type SandboxComparisonResult,
  type ScriptAnnotation,
} from "@/lib/api-client";

export interface RuleProposalModalProps {
  sourceRef?: { script_id?: string; job_id?: string; ip_profile_id?: string; style_pack_id: string };
  extraction: RuleExtractionResult;
  topic: string;
  originalTitle: string;
  originalBody: string;
  annotations: ScriptAnnotation[];
  revisedTitle: string;
  revisedBody: string;
  userNote: string;
  architectureId: string;
  styleProfileId?: string | null;
  targetCountries: string[];
  targetSchools: string[];
  targetAudience: string;
  apiMode?: ApiMode;
  isAdmin?: boolean;
  onUpdateExtraction: (next: RuleExtractionResult) => void;
  onClose: () => void;
  onSubmitted: () => void | Promise<void>;
  onNotify?: (message: string) => void;
}

const SCOPE_LABELS: Record<string, { label: string; tone: "neutral" | "blue" | "purple" | "green" }> = {
  zero_token: { label: "禁用词 / 字数规范", tone: "green" },
  l1: { label: "全局写作规则", tone: "blue" },
  l2: { label: "语气风格", tone: "purple" },
  l3: { label: "个人偏好", tone: "neutral" },
  single_edit_only: { label: "仅改本篇", tone: "neutral" },
};

function formatOpSummary(op: RuleOperation): string {
  switch (op.op_type) {
    case "add_ban_words":
      return `新增禁用词：${(op.new_words || []).join("、")}`;
    case "remove_ban_words":
      return `移除禁用词：${(op.new_words || []).join("、")}`;
    case "update_limit":
      return `调整字数/数量规范 → ${op.new_limit_value}`;
    case "merge_l1_rules":
      return `合并精简规则：${op.new_text}`;
    case "upsert_l1_rule":
      return `全局规则：${op.new_text}`;
    case "delete_l1_rule":
      return `移除规则：${(op.target_rule_ids || []).join("、")}`;
    case "upsert_l2_rule":
      return `风格规则：${op.new_text}`;
    case "upsert_l3_rule":
      return `个人偏好：${op.new_text}`;
    default:
      return op.new_text || op.rationale || op.op_type;
  }
}

function formatCny(cny?: number): string {
  if (!cny || cny <= 0) return "";
  return `¥${cny.toFixed(cny < 0.01 ? 4 : 2)}`;
}

export function RuleProposalModal({
  sourceRef, extraction, topic, originalTitle, originalBody, annotations, revisedTitle, revisedBody, userNote,
  architectureId, styleProfileId, targetCountries, targetSchools, targetAudience,
  apiMode = "auto", isAdmin = false, onUpdateExtraction, onClose, onSubmitted, onNotify,
}: RuleProposalModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [refinementInput, setRefinementInput] = useState("");
  const [refining, setRefining] = useState(false);
  const [sandboxRunning, setSandboxRunning] = useState(false);
  const [sandboxResult, setSandboxResult] = useState<SandboxComparisonResult | null>(null);
  const [sandboxTab, setSandboxTab] = useState<"after" | "before">("after");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const node = dialogRef.current;
    node?.showModal();
    return () => node?.close();
  }, []);

  const scopeMeta = SCOPE_LABELS[extraction.recommended_scope || "l1"] || SCOPE_LABELS.l1;
  const allL3 = Boolean(extraction.operations.length && extraction.operations.every(op => op.target_scope === "l3"));
  const requiresSandbox = extraction.source_mode === "annotations" && !allL3 && extraction.operations.length > 0;
  const sandboxSatisfied = !requiresSandbox || sandboxResult !== null;
  const canSubmit = Boolean(extraction.operations.length && extraction.can_auto_apply_preview && sandboxSatisfied);

  async function handleRefine(withSandboxFeedback = false) {
    const note = refinementInput.trim() || (withSandboxFeedback ? "请结合沙盒试跑结果微调规则，使其更贴合批注意图" : "");
    if (!note || refining) return;
    setRefining(true);
    setError("");
    try {
      const next = await extractRuleProposal({
        ...sourceRef,
        source_mode: extraction.source_mode,
        topic: topic || originalTitle,
        original_title: originalTitle,
        original_body: originalBody,
        annotations: extraction.source_mode === "annotations" ? annotations : [],
        revised_title: extraction.source_mode === "direct_edit" ? revisedTitle : "",
        revised_body: extraction.source_mode === "direct_edit" ? revisedBody : "",
        user_note: userNote,
        refinement_note: note,
        previous_sandbox_result: withSandboxFeedback ? sandboxResult : null,
        architecture_id: architectureId,
        style_profile_id: styleProfileId,
        mode: apiMode,
      });
      onUpdateExtraction(next);
      setSandboxResult(null);
      setRefinementInput("");
      onNotify?.("已按补充意见重新抽象规则提案");
    } catch (err) {
      setError(err instanceof Error ? err.message : "重新抽象失败，请重试");
    } finally {
      setRefining(false);
    }
  }

  async function handleSandboxRerun() {
    if (!extraction.operations.length || sandboxRunning) return;
    setSandboxRunning(true);
    setError("");
    try {
      const res = await sandboxRerunRuleAgent({
        ...sourceRef,
        topic: topic || originalTitle || "留学口播选题",
        target_countries: targetCountries,
        target_schools: targetSchools,
        target_audience: targetAudience,
        architecture_id: architectureId,
        style_profile_id: styleProfileId,
        operations: extraction.operations,
        mode: apiMode,
      });
      setSandboxResult(res.sandbox_result);
      setSandboxTab("after");
      onNotify?.("试写对比完成");
    } catch (err) {
      setError(err instanceof Error ? err.message : "试写对比失败");
    } finally {
      setSandboxRunning(false);
    }
  }

  async function handleSubmit(publishImmediately: boolean) {
    if (!canSubmit || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      const res = await submitRuleProposal({
        ...sourceRef,
        source_mode: extraction.source_mode,
        source_topic: topic || originalTitle,
        original_title: originalTitle,
        original_body: originalBody,
        annotations: extraction.source_mode === "annotations" ? annotations : [],
        revised_title: extraction.source_mode === "direct_edit" ? revisedTitle : "",
        revised_body: extraction.source_mode === "direct_edit" ? revisedBody : "",
        diff_hunks: extraction.diff_hunks,
        user_note: userNote,
        summary: extraction.summary,
        operations: extraction.operations,
        conflict_report: extraction.conflict_report,
        agent_trace: extraction.agent_trace,
        sandbox_result: sandboxResult,
        architecture_id: architectureId,
        publish_immediately: publishImmediately,
      });
      if (res.applied_directly) {
        onNotify?.(
          res.scope === "member_isolated"
            ? "已保存到「我的规则」，仅对你使用当前 IP 生效"
            : res.scope === "l3"
              ? "已保存个人偏好"
              : "新规则已发布生效",
        );
      } else {
        onNotify?.("已提交管理员审批");
      }
      await onSubmitted();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交规则提案失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <dialog
      ref={dialogRef}
      className="wb-dialog wb-drawer wb-rule-drawer"
      aria-label="规则提案确认"
      style={{ margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", borderRadius: 0 }}
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => {
        if (event.target !== event.currentTarget) return;
        const box = event.currentTarget.getBoundingClientRect();
        if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) {
          onClose();
        }
      }}
    >
      <header className="wb-rule-drawer-head">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <Sparkles size={16} />
            <strong>规则建议确认</strong>
            <span className="wb-rule-scope-badge" data-tone={extraction.source_mode === "annotations" ? "blue" : "green"}>
              {extraction.source_mode === "annotations" ? "来自批注" : "来自改稿"}
            </span>
          </div>
          <p className="wb-rule-drawer-sub">{extraction.summary || extraction.assistant_reply}</p>
        </div>
        <button type="button" className="wb-icon-btn" aria-label="关闭" onClick={onClose}>
          <X size={18} />
        </button>
      </header>

      <div className="wb-rule-drawer-scroll">
        {error && <div className="wb-rule-alert" data-tone="error">{error}</div>}

        <section className="wb-rule-proposal-card">
          <div className="wb-rule-proposal-head">
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              <span className="wb-rule-scope-badge" data-tone={isAdmin ? scopeMeta.tone : "blue"}>
                {isAdmin ? scopeMeta.label : "仅本人 · 当前 IP"}
              </span>
              {extraction.self_healed && (
                <span className="wb-rule-scope-badge" data-tone="purple">已自动精简合并</span>
              )}
            </div>
            {extraction.cost_usage && extraction.cost_usage.cost_cny > 0 && (
              <span className="wb-rule-cost-tag">{formatCny(extraction.cost_usage.cost_cny)}</span>
            )}
          </div>

          {extraction.conflict_report.has_conflict ? (
            <div className="wb-rule-alert" data-tone="warn">
              <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 600 }}>
                <AlertTriangle size={14} />规则冲突提示
              </div>
              {extraction.conflict_report.resolution_note && <div>{extraction.conflict_report.resolution_note}</div>}
            </div>
          ) : extraction.operations.length > 0 ? (
            <div className="wb-rule-alert" data-tone="ok">
              <CheckCircle2 size={14} />
              <span>未发现规则冲突</span>
            </div>
          ) : null}

          <div className="wb-rule-budget-line">
            <span>{isAdmin ? "全局规则" : "我的规则"}：{extraction.budget_after.l1_count} / {extraction.budget_after.l1_max_count} 条</span>
            {extraction.preview_error && <span style={{ color: "var(--status-error)" }}>{extraction.preview_error}</span>}
          </div>

          {extraction.operations.length > 0 && (
            <div className="wb-rule-ops-list">
              {extraction.operations.map((op, i) => (
                <div key={i} className="wb-rule-op-item">
                  <div className="wb-rule-op-text">{formatOpSummary(op)}</div>
                </div>
              ))}
            </div>
          )}

          <div className="wb-rule-refine-row">
            <input
              value={refinementInput}
              disabled={refining || sandboxRunning || submitting}
              placeholder="补充修改要求以重新生成规则…"
              onChange={e => setRefinementInput(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing) void handleRefine(false); }}
            />
            <button type="button" className="wb-chip" disabled={!refinementInput.trim() || refining}
              onClick={() => void handleRefine(false)}>
              <RefreshCw size={13} />{refining ? "生成中…" : "重新生成"}
            </button>
          </div>
        </section>

        {extraction.source_mode === "direct_edit" && extraction.diff_hunks.length > 0 && (
          <section className="wb-rule-sandbox-box">
            <details className="wb-rule-details" open>
              <summary>查看修改对照（{extraction.diff_hunks.length} 处）</summary>
              <div style={{ display: "grid", gap: 8, marginTop: 8 }}>
                {extraction.diff_hunks.map((h, i) => (
                  <div key={i} className="wb-rule-op-item">
                    {h.before && <div style={{ fontSize: 12.5, color: "#9f1239", textDecoration: "line-through" }}>- {h.before}</div>}
                    {h.after && <div style={{ fontSize: 12.5, color: "#166534" }}>+ {h.after}</div>}
                  </div>
                ))}
              </div>
            </details>
          </section>
        )}

        {requiresSandbox && (
          <section className="wb-rule-sandbox-box">
            <div className="wb-rule-sandbox-head">
              <strong>试写效果对比</strong>
              <button
                type="button"
                className="wb-primary"
                style={{ minHeight: 32 }}
                disabled={!extraction.can_auto_apply_preview || sandboxRunning || submitting}
                onClick={() => void handleSandboxRerun()}
              >
                {sandboxRunning
                  ? <><Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} />试写中…</>
                  : <><FlaskConical size={14} />{sandboxResult ? "重新试写" : "试写对比"}</>}
              </button>
            </div>
            {sandboxResult && (
              <>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <div className="wb-rule-sandbox-metrics">
                    <span>评分 {sandboxResult.critic_score}</span>
                    {sandboxResult.cost_cny > 0 && <><span>·</span><span>{formatCny(sandboxResult.cost_cny)}</span></>}
                  </div>
                  <div className="wb-chips">
                    <button type="button" className="wb-chip" aria-pressed={sandboxTab === "after"}
                      onClick={() => setSandboxTab("after")}>试写新稿</button>
                    <button type="button" className="wb-chip" aria-pressed={sandboxTab === "before"}
                      onClick={() => setSandboxTab("before")}>当前原稿</button>
                  </div>
                </div>
                <div className="wb-rule-sandbox-content">
                  <div style={{ fontWeight: 600, marginBottom: 8 }}>
                    {sandboxTab === "after" ? sandboxResult.title : originalTitle}
                  </div>
                  <div style={{ whiteSpace: "pre-wrap" }}>
                    {sandboxTab === "after" ? sandboxResult.body : originalBody}
                  </div>
                </div>
                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button type="button" className="wb-chip" disabled={refining}
                    onClick={() => void handleRefine(true)}>
                    <RefreshCw size={13} />按试写效果微调规则
                  </button>
                </div>
              </>
            )}
          </section>
        )}
      </div>

      <footer className="wb-rule-modal-foot">
        <button type="button" className="wb-chip" disabled={submitting} onClick={onClose}>
          放弃
        </button>
        <div className="wb-chips">
          {allL3 ? (
            <button type="button" className="wb-primary" style={{ minHeight: 34 }}
              disabled={!canSubmit || submitting || sandboxRunning}
              onClick={() => void handleSubmit(true)}>
              {submitting ? "保存中…" : "保存偏好"}
            </button>
          ) : isAdmin ? (
            <>
              <button type="button" className="wb-chip"
                disabled={!canSubmit || submitting || sandboxRunning}
                onClick={() => void handleSubmit(false)}>
                暂存待审
              </button>
              <button type="button" className="wb-primary" style={{ minHeight: 34 }}
                disabled={!canSubmit || submitting || sandboxRunning}
                title={!sandboxSatisfied ? "请先点击试写对比" : undefined}
                onClick={() => void handleSubmit(true)}>
                {submitting ? "发布中…" : "发布生效"}
              </button>
            </>
          ) : (
            <button type="button" className="wb-primary" style={{ minHeight: 34 }}
              disabled={!canSubmit || submitting || sandboxRunning}
              title={!sandboxSatisfied ? "请先点击试写对比" : undefined}
              onClick={() => void handleSubmit(true)}>
              {submitting ? "保存中…" : (sandboxSatisfied ? "保存到当前 IP" : "请先试写对比")}
            </button>
          )}
        </div>
      </footer>
    </dialog>
  );
}
