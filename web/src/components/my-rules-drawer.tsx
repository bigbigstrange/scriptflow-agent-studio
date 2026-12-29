"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw, ShieldAlert, SlidersHorizontal, Trash2, X } from "lucide-react";
import {
  deleteMyRule,
  fetchMyRules,
  removeMyBanWord,
  toggleMyRule,
  type BanListName,
  type MyRulesResponse,
} from "@/lib/api-client";

const BAN_LIST_LABELS: Record<BanListName, string> = {
  written_jargon: "书面禁词",
  unexplained_jargon: "生僻黑话",
  prompt_example_echo: "防套话词表",
};

export interface MyRulesDrawerProps {
  ipId: string;
  ipName: string;
  open: boolean;
  onClose: () => void;
  onNotify?: (message: string) => void;
  onRulesChanged?: () => void | Promise<void>;
}

export function MyRulesDrawer({
  ipId, ipName, open,
  onClose,
  onNotify,
  onRulesChanged,
}: MyRulesDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [data, setData] = useState<MyRulesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");

  const loadMine = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await fetchMyRules(ipId);
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载我的规则失败");
    } finally {
      setLoading(false);
    }
  }, [ipId]);

  useEffect(() => {
    const node = dialogRef.current;
    if (!node) return;
    if (open) {
      if (!node.open) node.showModal();
      void loadMine();
    } else if (node.open) {
      node.close();
    }
  }, [open, loadMine]);

  if (!open) return null;

  async function runAction(id: string, fn: () => Promise<unknown>, msg: string) {
    setBusyId(id);
    setError("");
    try {
      await fn();
      await loadMine();
      await onRulesChanged?.();
      onNotify?.(msg);
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusyId(null);
    }
  }

  const rules = data?.rules ?? [];
  const budget = data?.budget;
  const banLists = data?.ban_word_lists;
  const totalBanWords = budget?.ban_words_count ?? 0;

  return (
    <dialog
      ref={dialogRef}
      className="wb-dialog wb-drawer wb-rule-drawer"
      aria-label="我的规则"
      style={{ margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", borderRadius: 0 }}
      onCancel={event => {
        event.preventDefault();
        onClose();
      }}
      onClick={event => {
        if (event.target !== event.currentTarget) return;
        const box = event.currentTarget.getBoundingClientRect();
        if (
          event.clientX < box.left ||
          event.clientX > box.right ||
          event.clientY < box.top ||
          event.clientY > box.bottom
        ) {
          onClose();
        }
      }}
    >
      <header className="wb-rule-drawer-head">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <SlidersHorizontal size={16} />
            <strong>我的规则</strong>
            {budget && (
              <span className="wb-rule-scope-badge" data-tone="blue">
                {budget.rule_count} / {budget.max_rule_count} 条
              </span>
            )}
          </div>
          <p className="wb-rule-drawer-sub">仅对你使用「{ipName}」生效，团队管理员可查看</p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button
            type="button"
            className="wb-icon-btn"
            aria-label="刷新"
            disabled={loading || busyId !== null}
            onClick={() => void loadMine()}
          >
            <RefreshCw size={15} style={loading ? { animation: "spin 1s linear infinite" } : undefined} />
          </button>
          <button type="button" className="wb-icon-btn" aria-label="关闭" onClick={onClose}>
            <X size={18} />
          </button>
        </div>
      </header>

      <div className="wb-rule-drawer-scroll">
        {error && <div className="wb-rule-alert" data-tone="error">{error}</div>}
        {loading && !data && <div className="wb-empty">正在加载我的规则…</div>}

        <section className="wb-rule-proposal-card" style={{ display: "grid", gap: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong style={{ fontSize: 14 }}>我的写稿规则</strong>
            {budget && (
              <small style={{ color: "var(--text-muted)" }}>
                {budget.rule_chars} / {budget.max_rule_chars} 字
              </small>
            )}
          </div>
          {rules.length ? (
            <div style={{ display: "grid", gap: 8 }}>
              {rules.map(rule => (
                <div
                  key={rule.id}
                  className="wb-rule-op-item"
                  style={{ display: "grid", gap: 8, opacity: rule.enabled ? 1 : 0.55 }}
                >
                  <div style={{ fontSize: 13.5, lineHeight: 1.6 }}>{rule.text}</div>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <small style={{ color: "var(--text-muted)" }}>
                      {rule.enabled ? "已生效" : "已停用"}
                    </small>
                    <div className="wb-chips">
                      <button
                        type="button"
                        className="wb-chip"
                        disabled={busyId !== null}
                        onClick={() =>
                          void runAction(
                            `toggle:${rule.id}`,
                            () => toggleMyRule(rule.id, !rule.enabled, ipId),
                            rule.enabled ? "已停用该条规则" : "已重新启用该条规则",
                          )
                        }
                      >
                        {rule.enabled ? "停用" : "启用"}
                      </button>
                      <button
                        type="button"
                        className="wb-chip"
                        disabled={busyId !== null}
                        onClick={() => {
                          if (window.confirm("确认删除这条个人规则？")) {
                            void runAction(`del:${rule.id}`, () => deleteMyRule(rule.id, ipId), "已删除该条规则");
                          }
                        }}
                      >
                        <Trash2 size={13} />删除
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="wb-empty" style={{ padding: "18px 8px" }}>
              还没有沉淀个人规则，成稿后可通过「批注」或「微调」确认保存。
            </div>
          )}
        </section>

        {banLists && totalBanWords > 0 && (
          <section className="wb-rule-proposal-card" style={{ display: "grid", gap: 10 }}>
            <strong style={{ fontSize: 14, display: "flex", alignItems: "center", gap: 6 }}>
              <ShieldAlert size={15} />我的禁用词（{totalBanWords}）
            </strong>
            {(["written_jargon", "unexplained_jargon", "prompt_example_echo"] as BanListName[]).map(listName => {
              const words = banLists[listName] || [];
              if (!words.length) return null;
              return (
                <div key={listName} style={{ display: "grid", gap: 6 }}>
                  <small style={{ color: "var(--text-muted)" }}>{BAN_LIST_LABELS[listName]}</small>
                  <div className="wb-chips">
                    {words.map(word => (
                      <span key={word} className="wb-ban-tag">
                        {word}
                        <button
                          type="button"
                          aria-label={`移除 ${word}`}
                          disabled={busyId !== null}
                          onClick={() =>
                            void runAction(
                              `ban:${listName}:${word}`,
                              () => removeMyBanWord(listName, word, ipId),
                              `已移除「${word}」`,
                            )
                          }
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              );
            })}
          </section>
        )}
      </div>
    </dialog>
  );
}
