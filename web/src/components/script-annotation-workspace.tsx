"use client";

import { useMemo, useState } from "react";
import { Loader2, MessageSquarePlus, Pencil, Sparkles, Trash2, X } from "lucide-react";
import { createClientId, type ScriptAnnotation } from "@/lib/api-client";

interface ScriptAnnotationWorkspaceProps {
  title: string;
  body: string;
  authorName: string;
  annotations: ScriptAnnotation[];
  extracting: boolean;
  onChangeAnnotations: (next: ScriptAnnotation[]) => void;
  onExtractRules: () => void;
  onClose: () => void;
}

interface PendingDraft {
  target_scope: "title" | "body";
  start_offset: number;
  end_offset: number;
  selected_text: string;
}

function renderHighlightedText(
  text: string,
  annotations: ScriptAnnotation[],
  activeId: string | null,
  onSelectAnnotation: (id: string) => void,
) {
  if (!annotations.length) return text;
  const ranges = annotations
    .filter(a => a.selected_text && text.includes(a.selected_text))
    .map(a => {
      const idx = text.indexOf(a.selected_text);
      return { id: a.id, start: idx, end: idx + a.selected_text.length };
    })
    .filter(r => r.start >= 0 && r.end > r.start)
    .sort((a, b) => a.start - b.start);

  if (!ranges.length) return text;

  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  for (const r of ranges) {
    if (r.start < cursor) continue;
    if (r.start > cursor) nodes.push(text.slice(cursor, r.start));
    nodes.push(
      <mark
        key={`${r.id}-${r.start}`}
        className="wb-ann-mark"
        data-active={activeId === r.id}
        onClick={event => {
          event.stopPropagation();
          onSelectAnnotation(r.id);
        }}
      >
        {text.slice(r.start, r.end)}
      </mark>,
    );
    cursor = r.end;
  }
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

export function ScriptAnnotationWorkspace({
  title, body, authorName, annotations, extracting,
  onChangeAnnotations, onExtractRules, onClose,
}: ScriptAnnotationWorkspaceProps) {
  const [activeId, setActiveId] = useState<string | null>(null);
  const [pending, setPending] = useState<PendingDraft | null>(null);
  const [draftComment, setDraftComment] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState("");

  const paragraphs = useMemo(() => {
    const raw = body.split(/\n{2,}/).map(p => p.trim()).filter(Boolean);
    return raw.length ? raw : [body];
  }, [body]);

  function captureSelection(scope: "title" | "body", fallbackText: string) {
    const sel = window.getSelection();
    const picked = sel?.toString().trim() || "";
    const selectedText = picked.length >= 2 ? picked.slice(0, 120) : fallbackText.slice(0, 80);
    const full = scope === "title" ? title : body;
    const start = Math.max(0, full.indexOf(selectedText));
    setPending({
      target_scope: scope,
      start_offset: start,
      end_offset: start + selectedText.length,
      selected_text: selectedText,
    });
    setDraftComment("");
  }

  function handleMouseUpCapture(scope: "title" | "body") {
    const sel = window.getSelection();
    const picked = sel?.toString().trim() || "";
    if (picked.length < 2) return;
    const full = scope === "title" ? title : body;
    const start = Math.max(0, full.indexOf(picked));
    setPending({
      target_scope: scope,
      start_offset: start,
      end_offset: start + picked.length,
      selected_text: picked.slice(0, 120),
    });
    setDraftComment("");
  }

  function addAnnotation() {
    if (!pending || !draftComment.trim()) return;
    const created: ScriptAnnotation = {
      id: `ann_${createClientId().slice(0, 8)}`,
      target_scope: pending.target_scope,
      start_offset: pending.start_offset,
      end_offset: pending.end_offset,
      selected_text: pending.selected_text,
      comment: draftComment.trim(),
      author_name: authorName || "运营同事",
      created_at: new Date().toISOString(),
    };
    onChangeAnnotations([...annotations, created]);
    setActiveId(created.id);
    setPending(null);
    setDraftComment("");
  }

  function saveEdit(id: string) {
    if (!editingText.trim()) return;
    onChangeAnnotations(annotations.map(a => a.id === id ? { ...a, comment: editingText.trim() } : a));
    setEditingId(null);
    setEditingText("");
  }

  function removeAnnotation(id: string) {
    onChangeAnnotations(annotations.filter(a => a.id !== id));
    if (activeId === id) setActiveId(null);
  }

  const titleAnnotations = annotations.filter(a => a.target_scope === "title");
  const bodyAnnotations = annotations.filter(a => a.target_scope === "body");

  return (
    <section className="wb-v22-workspace">
      <header className="wb-v22-bar">
        <strong>批注模式</strong>
        <button type="button" className="wb-chip" onClick={onClose}>
          <X size={14} />返回编辑
        </button>
      </header>

      <div className="wb-ann-layout">
        <div className="wb-ann-doc">
          <div className="wb-ann-block" onMouseUp={() => handleMouseUpCapture("title")}>
            <div className="wb-ann-block-text wb-ann-title">
              {renderHighlightedText(title, titleAnnotations, activeId, setActiveId)}
            </div>
            <button
              type="button"
              className="wb-ann-bubble-btn"
              title="对标题添加批注"
              aria-label="对标题添加批注"
              onClick={() => captureSelection("title", title)}
            >
              <MessageSquarePlus size={15} />
            </button>
          </div>

          {paragraphs.map((para, idx) => (
            <div key={idx} className="wb-ann-block" onMouseUp={() => handleMouseUpCapture("body")}>
              <div className="wb-ann-block-text" style={{ whiteSpace: "pre-wrap" }}>
                {renderHighlightedText(para, bodyAnnotations, activeId, setActiveId)}
              </div>
              <button
                type="button"
                className="wb-ann-bubble-btn"
                title={`对第 ${idx + 1} 段添加批注`}
                aria-label={`对第 ${idx + 1} 段添加批注`}
                onClick={() => captureSelection("body", para)}
              >
                <MessageSquarePlus size={15} />
              </button>
            </div>
          ))}
        </div>

        <aside className="wb-ann-rail" aria-label="批注卡片栏">
          <div className="wb-ann-rail-head">
            <strong>批注列表（{annotations.length}）</strong>
          </div>

          {pending && (
            <div className="wb-ann-card is-composer">
              <div className="wb-ann-card-quote">
                {pending.target_scope === "title" ? "标题" : "正文"}：「{pending.selected_text.slice(0, 48)}
                {pending.selected_text.length > 48 ? "…" : ""}」
              </div>
              <textarea
                autoFocus
                rows={3}
                value={draftComment}
                placeholder="输入批注意见，例如：标题补充搜索关键词…"
                onChange={e => setDraftComment(e.target.value)}
                onKeyDown={e => {
                  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") addAnnotation();
                }}
              />
              <div className="wb-chips" style={{ justifyContent: "flex-end" }}>
                <button type="button" className="wb-chip" onClick={() => setPending(null)}>取消</button>
                <button type="button" className="wb-primary" style={{ minHeight: 32 }}
                  disabled={!draftComment.trim()} onClick={addAnnotation}>
                  保存批注
                </button>
              </div>
            </div>
          )}

          {!annotations.length && !pending && (
            <div className="wb-empty" style={{ padding: "32px 12px" }}>
              划选文字或点击右侧气泡添加批注
            </div>
          )}

          {annotations.map(ann => {
            const initial = Array.from(ann.author_name || "运")[0] || "运";
            const isEditing = editingId === ann.id;
            return (
              <article
                key={ann.id}
                className="wb-ann-card"
                data-active={activeId === ann.id}
                onClick={() => setActiveId(ann.id)}
              >
                <div className="wb-ann-card-head">
                  <div className="wb-ann-author">
                    <span className="wb-ann-avatar">{initial}</span>
                    <div>
                      <strong>{ann.author_name || "运营同事"}</strong>
                      <time>{new Date(ann.created_at).toLocaleString("zh-CN", { hour12: false })}</time>
                    </div>
                  </div>
                  <div className="wb-ann-card-actions" onClick={e => e.stopPropagation()}>
                    <button type="button" className="wb-icon-btn" aria-label="编辑批注"
                      onClick={() => { setEditingId(ann.id); setEditingText(ann.comment); }}>
                      <Pencil size={13} />
                    </button>
                    <button type="button" className="wb-icon-btn" aria-label="删除批注"
                      onClick={() => removeAnnotation(ann.id)}>
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
                {ann.selected_text && (
                  <div className="wb-ann-card-quote">
                    {ann.target_scope === "title" ? "标题" : "摘录"}：{ann.selected_text.slice(0, 44)}
                    {ann.selected_text.length > 44 ? "…" : ""}
                  </div>
                )}
                {isEditing ? (
                  <div style={{ display: "grid", gap: 6 }} onClick={e => e.stopPropagation()}>
                    <textarea rows={2} value={editingText} onChange={e => setEditingText(e.target.value)} />
                    <div className="wb-chips" style={{ justifyContent: "flex-end" }}>
                      <button type="button" className="wb-chip" onClick={() => setEditingId(null)}>取消</button>
                      <button type="button" className="wb-primary" style={{ minHeight: 28 }}
                        onClick={() => saveEdit(ann.id)}>保存</button>
                    </div>
                  </div>
                ) : (
                  <div className="wb-ann-card-body">{ann.comment}</div>
                )}
              </article>
            );
          })}
        </aside>
      </div>

      <footer className="wb-v22-foot" style={{ justifyContent: "flex-end" }}>
        <button
          type="button"
          className="wb-primary"
          disabled={!annotations.length || extracting}
          onClick={onExtractRules}
        >
          {extracting
            ? <><Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />分析中…</>
            : <><Sparkles size={15} />生成规则建议（{annotations.length}）→</>}
        </button>
      </footer>
    </section>
  );
}
