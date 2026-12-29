"use client";

import { useMemo } from "react";
import { Loader2, Sparkles, X } from "lucide-react";

interface ScriptDirectEditWorkspaceProps {
  originalTitle: string;
  originalBody: string;
  revisedTitle: string;
  revisedBody: string;
  userNote: string;
  extracting: boolean;
  onChangeRevisedTitle: (value: string) => void;
  onChangeRevisedBody: (value: string) => void;
  onChangeUserNote: (value: string) => void;
  onExtractRules: () => void;
  onApply: () => void;
  preview: boolean;
  onClose: () => void;
}

export function ScriptDirectEditWorkspace({
  originalTitle, originalBody, revisedTitle, revisedBody, userNote, extracting,
  onChangeRevisedTitle, onChangeRevisedBody, onChangeUserNote, onExtractRules, onClose, onApply, preview,
}: ScriptDirectEditWorkspaceProps) {
  const diffStats = useMemo(() => {
    const titleChanged = originalTitle.trim() !== revisedTitle.trim();
    const origLines = originalBody.split("\n").map(l => l.trim()).filter(Boolean);
    const revLines = revisedBody.split("\n").map(l => l.trim()).filter(Boolean);
    const revSet = new Set(revLines);
    const origSet = new Set(origLines);
    const changedOrigCount = origLines.filter(l => !revSet.has(l)).length;
    const addedRevCount = revLines.filter(l => !origSet.has(l)).length;
    return {
      titleChanged,
      changedOrigCount,
      addedRevCount,
      hasAnyChange: titleChanged || originalBody.trim() !== revisedBody.trim(),
      origLines,
      revSet,
    };
  }, [originalTitle, originalBody, revisedTitle, revisedBody]);

  return (
    <section className="wb-v22-workspace">
      <header className="wb-v22-bar">
        <strong>{preview ? "AI 改写对比" : "微调文稿"}</strong>
        <button type="button" className="wb-chip" onClick={onClose}>
          <X size={14} />放弃修改
        </button>
      </header>

      <div className="wb-direct-edit-grid">
        <div className="wb-direct-pane is-readonly">
          <div className="wb-direct-pane-head">
            <strong>原稿</strong>
            {diffStats.hasAnyChange && (
              <span className="wb-direct-diff-pill">
                删改 {diffStats.changedOrigCount} 行 · 新增 {diffStats.addedRevCount} 行
              </span>
            )}
          </div>
          <div className="wb-direct-title-ro" data-changed={diffStats.titleChanged}>
            {originalTitle}
          </div>
          <div className="wb-direct-body-ro">
            {originalBody.split("\n").map((line, i) => {
              const trimmed = line.trim();
              const modified = Boolean(trimmed) && !diffStats.revSet.has(trimmed);
              return (
                <div key={i} className="wb-direct-line" data-changed={modified}>
                  {line || "\u00A0"}
                </div>
              );
            })}
          </div>
        </div>

        <div className="wb-direct-pane is-editable">
          <div className="wb-direct-pane-head">
            <strong>修改稿</strong>
          </div>
          <input
            className="wb-direct-title-input"
            aria-label="修改标题"
            value={revisedTitle}
            placeholder="修改标题…"
            onChange={e => onChangeRevisedTitle(e.target.value)}
          />
          <textarea
            className="wb-direct-body-textarea"
            aria-label="修改正文"
            value={revisedBody}
            rows={Math.max(14, Math.min(28, revisedBody.split("\n").length + 3))}
            placeholder="直接修改正文…"
            onChange={e => onChangeRevisedBody(e.target.value)}
          />
        </div>
      </div>

      <div className="wb-direct-note-row">
        <input
          aria-label="修改重点"
          value={userNote}
          disabled={extracting}
          placeholder="可选：补充一句修改重点…"
          onChange={e => onChangeUserNote(e.target.value)}
        />
      </div>

      <footer className="wb-v22-foot" style={{ justifyContent: "flex-end" }}>
        <button
          type="button"
          className="wb-chip"
          disabled={(!diffStats.hasAnyChange && !userNote.trim()) || extracting}
          onClick={onExtractRules}
        >
          {extracting
            ? <><Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />分析中…</>
            : <><Sparkles size={15} />提取偏好</>}
        </button>
        <button type="button" className="wb-primary" disabled={extracting || !diffStats.hasAnyChange || !revisedBody.trim() || !revisedTitle.trim()} onClick={onApply}>应用到本稿</button>
      </footer>
    </section>
  );
}
