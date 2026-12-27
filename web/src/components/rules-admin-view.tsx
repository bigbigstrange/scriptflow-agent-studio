"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, ArrowUpRight, Check, History, RotateCcw, ShieldAlert, Trash2, Users, X } from "lucide-react";
import {
  approveRuleProposal, deleteAdminMemberRule, deleteL1Rule, fetchActiveRules, fetchAdminMemberRules,
  fetchRuleProposals, fetchRuleVersions, promoteAdminMemberRule, rejectRuleProposal,
  removeAdminMemberBanWord, removeBanWord, rollbackRuleVersion, toggleAdminMemberRule, toggleL1Rule,
  type ActiveRulesResponse, type AdminMemberRuleSpace, type BanListName, type RuleOperation,
  type RuleProposalRecord, type RuleVersionItem,
} from "@/lib/api-client";

const BAN_LIST_LABELS: Record<BanListName, string> = {
  written_jargon: "书面分析禁词",
  unexplained_jargon: "圈内生僻黑话",
  prompt_example_echo: "防照抄示例句",
};

function formatOp(op: RuleOperation): string {
  switch (op.op_type) {
    case "add_ban_words":
      return `[禁用词] 新增：${(op.new_words || []).join("、")}`;
    case "remove_ban_words":
      return `[禁用词] 移除：${(op.new_words || []).join("、")}`;
    case "update_limit":
      return `[字数规范] 调整为 ${op.new_limit_value}`;
    case "merge_l1_rules":
      return `[合并规则] ${op.new_text}`;
    case "upsert_l1_rule":
      return `[全局规则] ${op.new_text}`;
    case "upsert_l2_rule":
      return `[风格规则] ${op.new_text}`;
    case "upsert_l3_rule":
      return `[个人偏好] ${op.new_text}`;
    default:
      return op.new_text || op.op_type;
  }
}

export function RulesAdminView({
  onNotify,
  onRulesChanged,
}: {
  onNotify?: (message: string) => void;
  onRulesChanged?: () => void | Promise<void>;
}) {
  const [tab, setTab] = useState<"proposals" | "active" | "members" | "versions">("proposals");
  const [proposalFilter, setProposalFilter] = useState<"pending" | "processed">("pending");
  const [selectedMemberKey, setSelectedMemberKey] = useState<string>("all");
  const [activeRules, setActiveRules] = useState<ActiveRulesResponse | null>(null);
  const [proposals, setProposals] = useState<RuleProposalRecord[]>([]);
  const [memberSpaces, setMemberSpaces] = useState<AdminMemberRuleSpace[]>([]);
  const [versions, setVersions] = useState<RuleVersionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [rulesRes, propRes, verRes, memRes] = await Promise.all([
        fetchActiveRules(),
        fetchRuleProposals(),
        fetchRuleVersions(),
        fetchAdminMemberRules(),
      ]);
      setActiveRules(rulesRes);
      setProposals(propRes.proposals);
      setVersions(verRes.versions);
      setMemberSpaces(memRes.members || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载写稿规则库失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function runAction(id: string, fn: () => Promise<unknown>, successMessage: string) {
    setBusyId(id);
    setError("");
    try {
      await fn();
      await loadAll();
      await onRulesChanged?.();
      onNotify?.(successMessage);
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusyId(null);
    }
  }

  const budget = activeRules?.budget;
  const pendingProposals = proposals.filter(p => p.status === "pending_approval");
  const processedProposals = proposals.filter(p => p.status !== "pending_approval");
  const pendingCount = pendingProposals.length;
  const visibleProposals = proposalFilter === "pending" ? pendingProposals : processedProposals;

  return (
    <section className="wb-history">
      <header className="wb-audit-head">
        <div>
          <h1>写稿规则库</h1>
        </div>
        <button className="wb-chip" disabled={loading || busyId !== null} onClick={() => void loadAll()}>
          刷新
        </button>
      </header>

      {budget && (
        <div className="wb-audit-cards" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
          <article className="wb-audit-card">
            <div className="wb-audit-sub">当前版本</div>
            <div className="wb-audit-value">v{budget.active_version}</div>
            <div className="wb-audit-sub">{activeRules?.updated_by || "系统"}</div>
          </article>
          <article className="wb-audit-card">
            <div className="wb-audit-sub">全局规则</div>
            <div className="wb-audit-value">{budget.l1_count} / {budget.l1_max_count} 条</div>
            <div className="wb-audit-sub">{budget.l1_chars} / {budget.l1_max_chars} 字</div>
          </article>
          <article className="wb-audit-card">
            <div className="wb-audit-sub">禁用词库</div>
            <div className="wb-audit-value">{budget.zero_token_ban_words_count} 词</div>
            <div className="wb-audit-sub">{budget.l2_profiles_count} 套风格</div>
          </article>
          <article className="wb-audit-card">
            <div className="wb-audit-sub">待审批</div>
            <div className="wb-audit-value">{pendingCount} 条</div>
            <div className="wb-audit-sub">共 {proposals.length} 条记录</div>
          </article>
        </div>
      )}

      <div className="wb-tabs" role="tablist" aria-label="规则管理分区" style={{ marginBottom: 16 }}>
        <button role="tab" aria-selected={tab === "proposals"} onClick={() => setTab("proposals")}>
          待审批提案 {pendingCount > 0 ? `(${pendingCount})` : ""}
        </button>
        <button role="tab" aria-selected={tab === "active"} onClick={() => setTab("active")}>
          全站全局规则
        </button>
        <button role="tab" aria-selected={tab === "members"} onClick={() => setTab("members")}>
          成员独立规则 ({memberSpaces.length})
        </button>
        <button role="tab" aria-selected={tab === "versions"} onClick={() => setTab("versions")}>
          版本历史与回滚 ({versions.length})
        </button>
      </div>

      {error && <div className="wb-rule-alert" data-tone="error" style={{ marginBottom: 14 }}>{error}</div>}
      {loading && !activeRules && <div className="wb-empty">正在加载规则库…</div>}

      {tab === "proposals" && (
        <div className="wb-rules-stack">
          <div className="wb-chips" role="group" aria-label="提案状态筛选">
            <button
              type="button"
              className="wb-chip"
              aria-pressed={proposalFilter === "pending"}
              onClick={() => setProposalFilter("pending")}
            >
              待审批 ({pendingProposals.length})
            </button>
            <button
              type="button"
              className="wb-chip"
              aria-pressed={proposalFilter === "processed"}
              onClick={() => setProposalFilter("processed")}
            >
              已处理 ({processedProposals.length})
            </button>
          </div>
          {!visibleProposals.length && !loading && (
            <div className="wb-empty">
              {proposalFilter === "pending" ? "暂无待审批提案" : "暂无已处理提案"}
            </div>
          )}
          {visibleProposals.map(prop => (
            <article key={prop.proposal_id} className="wb-panel" style={{ display: "grid", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span className="wb-status-pill" data-enabled={prop.status === "approved"}>
                    {prop.status === "pending_approval" ? "待审批" : prop.status === "approved" ? "已发布" : "已驳回"}
                  </span>
                  <span className="wb-rule-scope-badge" data-tone={prop.source_mode === "annotations" ? "blue" : "green"}>
                    {prop.source_mode === "annotations" ? "来自批注" : "来自改稿"}
                  </span>
                  <strong>{prop.summary || "规则建议"}</strong>
                </div>
                <small style={{ color: "var(--text-muted)" }}>
                  {prop.proposer_name} · {new Date(prop.created_at).toLocaleString("zh-CN")}
                </small>
              </div>

              {prop.annotations.length > 0 && (
                <div style={{ fontSize: 12.5, color: "var(--text-secondary)", display: "grid", gap: 4 }}>
                  {prop.annotations.map(a => (
                    <div key={a.id}>
                      • [{a.target_scope === "title" ? "标题" : "正文"}批注] {a.selected_text ? `「${a.selected_text.slice(0, 28)}」→ ` : ""}{a.comment}
                    </div>
                  ))}
                </div>
              )}

              {prop.user_note && (
                <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                  补充说明：{prop.user_note}
                </div>
              )}

              <div className="wb-rule-ops-list">
                {prop.operations.map((op, i) => (
                  <div key={i} className="wb-rule-op-item">
                    <div className="wb-rule-op-text">{formatOp(op)}</div>
                    {op.rationale && <div className="wb-rule-op-rationale">{op.rationale}</div>}
                  </div>
                ))}
              </div>

              {prop.conflict_report.has_conflict && (
                <div className="wb-rule-alert" data-tone="warn">
                  <AlertTriangle size={14} />
                  <span>{prop.conflict_report.conflict_explanation || prop.conflict_report.resolution_note}</span>
                </div>
              )}

              {prop.sandbox_result && (
                <details className="wb-rule-details">
                  <summary>查看试写对比（评分 {prop.sandbox_result.critic_score}）</summary>
                  <div className="wb-rule-compare-grid">
                    <div>
                      <strong>原稿：{prop.original_title}</strong>
                      <pre>{prop.original_body}</pre>
                    </div>
                    <div>
                      <strong>试写新稿：{prop.sandbox_result.title}</strong>
                      <pre>{prop.sandbox_result.body}</pre>
                    </div>
                  </div>
                </details>
              )}

              {prop.source_mode === "direct_edit" && prop.revised_body && (
                <details className="wb-rule-details">
                  <summary>查看原稿与修改稿对比</summary>
                  <div className="wb-rule-compare-grid">
                    <div>
                      <strong>原稿：{prop.original_title}</strong>
                      <pre>{prop.original_body}</pre>
                    </div>
                    <div>
                      <strong>修改稿：{prop.revised_title || prop.original_title}</strong>
                      <pre>{prop.revised_body}</pre>
                    </div>
                  </div>
                </details>
              )}

              {prop.status === "pending_approval" && (
                <div className="wb-chips" style={{ justifyContent: "flex-end" }}>
                  <button className="wb-chip" disabled={busyId !== null} onClick={() => {
                    const reason = window.prompt("可选：填写驳回原因", "暂不纳入全局规则");
                    if (reason !== null) {
                      void runAction(prop.proposal_id, () => rejectRuleProposal(prop.proposal_id, reason), "已驳回该提案");
                    }
                  }}><X size={14} />驳回</button>
                  <button className="wb-primary" style={{ minHeight: 34 }} disabled={busyId !== null}
                    onClick={() => void runAction(prop.proposal_id, () => approveRuleProposal(prop.proposal_id), "已批准并热发布生效")}>
                    <Check size={14} />一键批准发布
                  </button>
                </div>
              )}
              {prop.status !== "pending_approval" && prop.reviewed_by && (
                <small style={{ color: "var(--text-muted)" }}>
                  审核人：{prop.reviewed_by}{prop.review_note ? ` · 备注：${prop.review_note}` : ""}
                </small>
              )}
            </article>
          ))}
        </div>
      )}

      {tab === "active" && activeRules && (
        <div className="wb-rules-stack">
          <article className="wb-panel" style={{ display: "grid", gap: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h2 style={{ margin: 0, fontSize: 16 }}>全局写作规则</h2>
              <small style={{ color: "var(--text-muted)" }}>{budget?.l1_count} / {budget?.l1_max_count} 条 · {budget?.l1_chars} / {budget?.l1_max_chars} 字</small>
            </div>
            <div className="wb-table-wrap">
              <table className="wb-table">
                <thead>
                  <tr><th>编号</th><th>规则内容</th><th>生效标签</th><th>状态</th><th>操作</th></tr>
                </thead>
                <tbody>
                  {activeRules.l1_global_rules.map(rule => (
                    <tr key={rule.id}>
                      <td><code>{rule.id}</code></td>
                      <td style={{ maxWidth: 520, whiteSpace: "normal", lineHeight: 1.6 }}>{rule.text}</td>
                      <td>{rule.tags.join(", ")}</td>
                      <td><span className="wb-status-pill" data-enabled={rule.enabled}>{rule.enabled ? "启用" : "停用"}</span></td>
                      <td>
                        <div className="wb-chips">
                          <button className="wb-chip" disabled={busyId !== null}
                            onClick={() => void runAction(rule.id, () => toggleL1Rule(rule.id, !rule.enabled), rule.enabled ? `已停用 ${rule.id}` : `已启用 ${rule.id}`)}>
                            {rule.enabled ? "停用" : "启用"}
                          </button>
                          <button className="wb-chip" disabled={busyId !== null} onClick={() => {
                            if (window.confirm(`确认删除全局规则 ${rule.id}？后续仍可从版本历史回滚。`)) {
                              void runAction(rule.id, () => deleteL1Rule(rule.id), `已删除 ${rule.id}`);
                            }
                          }}><Trash2 size={13} />删除</button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </article>

          <article className="wb-panel" style={{ display: "grid", gap: 12 }}>
            <h2 style={{ margin: 0, fontSize: 16 }}>语气风格</h2>
            <div className="wb-rules-l2-grid">
              {activeRules.l2_style_profiles.map(profile => (
                <div key={profile.id} className="wb-rule-op-item">
                  <strong>{profile.name}</strong>
                  <div className="wb-rule-op-rationale" style={{ marginBottom: 6 }}>{profile.description}</div>
                  {profile.rules.map(r => (
                    <div key={r.id} style={{ fontSize: 12.5, lineHeight: 1.55, marginTop: 4 }}>• {r.text}</div>
                  ))}
                </div>
              ))}
            </div>
          </article>

          <article className="wb-panel" style={{ display: "grid", gap: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
              <h2 style={{ margin: 0, fontSize: 16, display: "flex", alignItems: "center", gap: 6 }}>
                <ShieldAlert size={16} />禁用词与字数规范
              </h2>
              <small style={{ color: "var(--text-muted)" }}>
                标题 &lt; {activeRules.numeric_limits.max_title_chars_exclusive} 字 · 正文 {activeRules.numeric_limits.min_body_chars}-{activeRules.numeric_limits.max_body_chars} 字 · 案例 ≤ {activeRules.numeric_limits.max_real_cases} 个
              </small>
            </div>
            {(["written_jargon", "unexplained_jargon", "prompt_example_echo"] as BanListName[]).map(listName => (
              <div key={listName} style={{ display: "grid", gap: 6 }}>
                <strong style={{ fontSize: 13 }}>{BAN_LIST_LABELS[listName]}（{activeRules.ban_word_lists[listName].length}）</strong>
                <div className="wb-chips">
                  {activeRules.ban_word_lists[listName].map(word => (
                    <span key={word} className="wb-ban-tag">
                      {word}
                      <button type="button" aria-label={`移除 ${word}`} disabled={busyId !== null}
                        onClick={() => void runAction(`${listName}:${word}`, () => removeBanWord(listName, word), `已移除「${word}」`)}>
                        ×
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </article>
        </div>
      )}

      {tab === "members" && (
        <div className="wb-rules-stack">
          <div className="wb-chips" role="group" aria-label="按成员筛选">
            <button
              type="button"
              className="wb-chip"
              aria-pressed={selectedMemberKey === "all"}
              onClick={() => setSelectedMemberKey("all")}
            >
              全部成员 ({memberSpaces.length})
            </button>
            {memberSpaces.map(space => (
              <button
                key={space.operator_key}
                type="button"
                className="wb-chip"
                aria-pressed={selectedMemberKey === space.operator_key}
                onClick={() => setSelectedMemberKey(space.operator_key)}
              >
                {space.display_name} ({space.budget.rule_count}条)
              </button>
            ))}
          </div>

          {memberSpaces
            .filter(s => selectedMemberKey === "all" || s.operator_key === selectedMemberKey)
            .map(space => (
              <article key={space.operator_key} className="wb-panel" style={{ display: "grid", gap: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                  <h2 style={{ margin: 0, fontSize: 16, display: "flex", alignItems: "center", gap: 6 }}>
                    <Users size={15} />
                    {space.display_name}
                  </h2>
                  <small style={{ color: "var(--text-muted)" }}>
                    个人规则 {space.budget.rule_count}/{space.budget.max_rule_count} 条 · {space.budget.rule_chars} 字 · 禁用词 {space.budget.ban_words_count} 个
                  </small>
                </div>

                {space.rules.length > 0 ? (
                  <div className="wb-table-wrap">
                    <table className="wb-table">
                      <thead>
                        <tr><th>编号</th><th>成员个人规则（仅本人可见生效）</th><th>状态</th><th>管理</th></tr>
                      </thead>
                      <tbody>
                        {space.rules.map(rule => (
                          <tr key={rule.id} style={{ opacity: rule.enabled ? 1 : 0.55 }}>
                            <td><strong>{rule.id}</strong></td>
                            <td style={{ whiteSpace: "normal", maxWidth: 460 }}>{rule.text}</td>
                            <td>{rule.enabled ? "已生效" : "已停用"}</td>
                            <td style={{ whiteSpace: "nowrap" }}>
                              <div className="wb-chips">
                                <button
                                  className="wb-chip"
                                  disabled={busyId !== null}
                                  onClick={() =>
                                    void runAction(
                                      `promote:${space.operator_key}:${rule.id}`,
                                      () => promoteAdminMemberRule(space.operator_key, rule.id),
                                      `已将「${space.display_name}」的规则提升为全站全局规则`,
                                    )
                                  }
                                >
                                  <ArrowUpRight size={13} />提升为全站规则
                                </button>
                                <button
                                  className="wb-chip"
                                  disabled={busyId !== null}
                                  onClick={() =>
                                    void runAction(
                                      `mtog:${space.operator_key}:${rule.id}`,
                                      () => toggleAdminMemberRule(space.operator_key, rule.id, !rule.enabled),
                                      rule.enabled ? "已停用该成员规则" : "已启用该成员规则",
                                    )
                                  }
                                >
                                  {rule.enabled ? "停用" : "启用"}
                                </button>
                                <button
                                  className="wb-chip"
                                  disabled={busyId !== null}
                                  onClick={() => {
                                    if (window.confirm(`确认删除成员「${space.display_name}」的规则 ${rule.id}？`)) {
                                      void runAction(
                                        `mdel:${space.operator_key}:${rule.id}`,
                                        () => deleteAdminMemberRule(space.operator_key, rule.id),
                                        "已删除该成员规则",
                                      );
                                    }
                                  }}
                                >
                                  <Trash2 size={13} />删除
                                </button>
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="wb-empty" style={{ padding: "10px 0" }}>暂无文字规则</div>
                )}

                {space.budget.ban_words_count > 0 && (
                  <div style={{ display: "grid", gap: 6 }}>
                    <strong style={{ fontSize: 13 }}>成员个人禁用词</strong>
                    {(["written_jargon", "unexplained_jargon", "prompt_example_echo"] as BanListName[]).map(listName => {
                      const words = space.ban_word_lists[listName] || [];
                      if (!words.length) return null;
                      return (
                        <div key={listName} className="wb-chips">
                          {words.map(word => (
                            <span key={word} className="wb-ban-tag">
                              {word}
                              <button
                                type="button"
                                aria-label={`移除 ${word}`}
                                disabled={busyId !== null}
                                onClick={() =>
                                  void runAction(
                                    `mban:${space.operator_key}:${listName}:${word}`,
                                    () => removeAdminMemberBanWord(space.operator_key, listName, word),
                                    `已移除成员「${space.display_name}」禁用词「${word}」`,
                                  )
                                }
                              >
                                ×
                              </button>
                            </span>
                          ))}
                        </div>
                      );
                    })}
                  </div>
                )}
              </article>
            ))}

          {!memberSpaces.length && !loading && (
            <div className="wb-empty">暂无成员沉淀独立规则</div>
          )}
        </div>
      )}

      {tab === "versions" && (
        <div className="wb-table-wrap">
          <table className="wb-table">
            <thead>
              <tr><th>版本号</th><th>变更摘要</th><th>操作人</th><th>规则 / 词库</th><th>时间</th><th>回滚</th></tr>
            </thead>
            <tbody>
              {versions.map(v => (
                <tr key={v.version}>
                  <td style={{ whiteSpace: "nowrap" }}><strong>v{v.version}</strong>{v.version === activeRules?.active_version && "（当前）"}</td>
                  <td style={{ whiteSpace: "normal", maxWidth: 420 }}>{v.summary}</td>
                  <td>{v.operator_name}</td>
                  <td>{v.l1_count} 条 / {v.ban_words_count} 词</td>
                  <td>{new Date(v.created_at).toLocaleString("zh-CN")}</td>
                  <td>
                    <button className="wb-chip" disabled={busyId !== null || v.version === activeRules?.active_version}
                      onClick={() => {
                        if (window.confirm(`确认一键回滚至历史版本 v${v.version}？全站下一篇写稿立即生效。`)) {
                          void runAction(`rb-${v.version}`, () => rollbackRuleVersion(v.version), `已回滚至 v${v.version} 并热生效`);
                        }
                      }}>
                      <RotateCcw size={13} />回滚到此版本
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!versions.length && !loading && <div className="wb-empty"><History size={16} />暂无版本历史</div>}
        </div>
      )}
    </section>
  );
}
