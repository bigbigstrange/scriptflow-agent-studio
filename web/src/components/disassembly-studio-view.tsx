"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen, Check, CheckCircle2, ChevronDown, ChevronRight, ChevronUp,
  Download, FileJson, FileText, Link2, Loader2, Plus, Settings2,
  Sparkles, Upload, Video, X,
} from "lucide-react";
import {
  deleteDisassemblyJob, deleteStylePack, fetchDisassemblyJobs, pollDisassemblyJob,
  publishDisassemblyJob, readCreatorHandbook, startDisassemblyFromMedia,
  startDisassemblyFromText, startDisassemblyFromUrl,
  type ApiMode, type CreatorHandbookDetail, type DisassemblyJobRecord, type StylePackMeta,
} from "@/lib/api-client";

interface DisassemblyStudioViewProps {
  stylePacks: StylePackMeta[];
  apiMode: ApiMode;
  isAdmin?: boolean;
  embedded?: boolean;
  onStylePacksChanged: () => void | Promise<void>;
  onUseStylePack?: (packId: string) => void;
  onNotify: (message: string) => void;
}

const ARCHETYPE_OPTIONS = [
  { id: "solo_deep_knowledge", label: "深度知识拆解（700–850字）" },
  { id: "short_sharp_pain", label: "短平快犀利避坑（250–450字）" },
  { id: "story_dialogue_reversal", label: "案例反转拆局（350–650字）" },
] as const;

const LIMIT_PRESETS = [10, 15, 20, 30] as const;

const STATUS_LABELS: Record<DisassemblyJobRecord["status"], string> = {
  queued: "准备中",
  collecting: "读取作品中",
  transcribing: "提取语音中",
  diagnosing: "分析风格中",
  extracting: "提炼结构中",
  awaiting_confirmation: "待保存",
  published: "已保存",
  error: "未完成",
};

const RUNNING_HINTS: Record<DisassemblyJobRecord["status"], string> = {
  queued: "排队准备中，马上开始…",
  collecting: "正在按热度读取该博主的高赞视频…",
  transcribing: "正在提取视频口播逐字稿…",
  diagnosing: "正在分析口播节奏与表达特点…",
  extracting: "正在提炼可复用的叙事架构与开头公式…",
  awaiting_confirmation: "已提炼完成，确认风格名称与结构后即可保存",
  published: "已保存到你的知识库，可随时用于写稿",
  error: "本次拆解未能完成",
};

function isRunningStatus(status: DisassemblyJobRecord["status"]) {
  return ["queued", "collecting", "transcribing", "diagnosing", "extracting"].includes(status);
}

function resolvePipelineSteps(job: DisassemblyJobRecord) {
  const order = ["collecting", "transcribing", "diagnosing", "extracting", "awaiting_confirmation", "published"];
  const idx = order.indexOf(job.status);
  const stateOf = (stepIndex: number): "done" | "active" | "pending" | "error" => {
    if (job.status === "error") return stepIndex === 0 ? "error" : "pending";
    if (job.status === "published" || job.status === "awaiting_confirmation") return "done";
    if (idx > stepIndex) return "done";
    if (idx === stepIndex) return "active";
    return "pending";
  };
  return [
    { label: "01 读取作品", state: job.source_adapter === "socialdatax" ? stateOf(0) : "done" as const },
    { label: "02 提取语音", state: stateOf(1) },
    { label: "03 分析风格", state: stateOf(2) },
    { label: "04 提炼结构", state: stateOf(3) },
  ];
}

export function DisassemblyStudioView({
  stylePacks,
  apiMode,
  isAdmin = false,
  embedded = false,
  onStylePacksChanged,
  onUseStylePack,
  onNotify,
}: DisassemblyStudioViewProps) {
  const [inputMode, setInputMode] = useState<"url" | "text" | "media">("url");
  const [showSettings, setShowSettings] = useState(false);
  const [showManualSources, setShowManualSources] = useState(false);

  // URL mode fields
  const [profileUrl, setProfileUrl] = useState("");
  const [creatorNickname, setCreatorNickname] = useState("");
  const [readLimit, setReadLimit] = useState<number>(20);
  const [customLimitInput, setCustomLimitInput] = useState("20");
  const [sortBy, setSortBy] = useState<"likes" | "engagement">("likes");
  const [saveVisibility, setSaveVisibility] = useState<"personal" | "shared">("personal");

  const parsedCustom = Number.parseInt(customLimitInput, 10);
  const resolvedReadLimit = Number.isFinite(parsedCustom)
    ? Math.max(1, Math.min(100, parsedCustom))
    : readLimit;

  // Manual fallback fields
  const [rawText, setRawText] = useState("");
  const [mediaFiles, setMediaFiles] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);

  // Jobs state
  const [jobs, setJobs] = useState<DisassemblyJobRecord[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string>("");

  // Editable confirmation state
  const [editPackId, setEditPackId] = useState("");
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editPublicLabel, setEditPublicLabel] = useState("");
  const [editArchetype, setEditArchetype] = useState<StylePackMeta["archetype"]>("short_sharp_pain");
  const [editVisibility, setEditVisibility] = useState<"personal" | "shared">("personal");
  const [editNotes, setEditNotes] = useState("");
  const [editForbidden, setEditForbidden] = useState<string[]>([]);
  const [newForbiddenInput, setNewForbiddenInput] = useState("");
  const [editArchIds, setEditArchIds] = useState<string[]>([]);
  const [publishing, setPublishing] = useState(false);

  // Collapsible report sections (all collapsed by default for clean reading)
  const [openHooks, setOpenHooks] = useState(false);
  const [openSamples, setOpenSamples] = useState(false);
  const [openAnchors, setOpenAnchors] = useState(false);
  const [openAdvanced, setOpenAdvanced] = useState(false);
  const [openSavedPacks, setOpenSavedPacks] = useState(false);

  // Handbook modal reader
  const [handbookModal, setHandbookModal] = useState<CreatorHandbookDetail | null>(null);
  const [loadingHandbook, setLoadingHandbook] = useState(false);
  const handbookDialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    if (handbookModal && handbookDialogRef.current && !handbookDialogRef.current.open) {
      handbookDialogRef.current.showModal();
    }
  }, [handbookModal]);

  const syncJobs = useCallback(async () => {
    try {
      const res = await fetchDisassemblyJobs();
      setJobs(res.jobs);
      setSelectedJobId(prev => prev || res.jobs[0]?.job_id || "");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载拆解记录失败");
    }
  }, [onNotify]);

  useEffect(() => {
    void syncJobs();
  }, [syncJobs]);

  const selectedJob = jobs.find(j => j.job_id === selectedJobId) || jobs[0] || null;
  const hasRunningJob = jobs.some(j => isRunningStatus(j.status));

  useEffect(() => {
    if (!hasRunningJob) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const runningIds = jobs.filter(j => isRunningStatus(j.status)).map(j => j.job_id);
        const updatedList = await Promise.all(runningIds.map(id => pollDisassemblyJob(id)));
        if (!active) return;
        const map = new Map(updatedList.map(j => [j.job_id, j]));
        setJobs(prev => prev.map(item => map.get(item.job_id) || item));
      } catch {
        // Retry next tick
      }
    }, 1500);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [hasRunningJob, jobs]);

  useEffect(() => {
    if (!selectedJob?.draft_pack) return;
    const m = selectedJob.draft_pack.manifest;
    setEditPackId(m.pack_id);
    setEditDisplayName(m.display_name);
    setEditPublicLabel(m.public_persona_label || "");
    setEditArchetype(m.archetype);
    setEditVisibility(isAdmin && (m.visibility === "shared" || selectedJob.visibility === "shared") ? "shared" : "personal");
    setEditNotes(m.notes || "");
    setEditForbidden(m.forbidden_identity_terms || []);
    setEditArchIds(selectedJob.draft_pack.patterns.architectures.map(a => a.id));
    setOpenHooks(false);
    setOpenSamples(false);
    setOpenAnchors(false);
    setOpenAdvanced(false);
  }, [selectedJob?.job_id, selectedJob?.status, isAdmin]);

  async function handleJsonFileImport(file: File | null) {
    if (!file) return;
    try {
      const text = await file.text();
      setRawText(text);
      try {
        const parsed = JSON.parse(text);
        const nick = parsed?.creator?.nickname;
        if (typeof nick === "string" && nick.trim() && !creatorNickname.trim()) {
          setCreatorNickname(nick.trim());
        }
        const url = parsed?.creator?.profile_url;
        if (typeof url === "string" && url.trim() && !profileUrl.trim()) {
          setProfileUrl(url.trim());
        }
      } catch {
        // Plain text
      }
      onNotify(`已导入：${file.name}`);
    } catch {
      onNotify("读取文件失败，请确认文件为文本格式");
    }
  }

  async function handleStartDisassembly() {
    if (submitting) return;
    const effectiveVisibility: "personal" | "shared" = isAdmin ? saveVisibility : "personal";
    setSubmitting(true);
    try {
      let created: DisassemblyJobRecord;
      if (inputMode === "url") {
        if (!profileUrl.trim()) {
          onNotify("请先粘贴小红书或抖音博主主页链接");
          return;
        }
        created = await startDisassemblyFromUrl({
          profile_url: profileUrl.trim(),
          limit: resolvedReadLimit,
          sort_by: sortBy,
          creator_nickname: creatorNickname.trim(),
          visibility: effectiveVisibility,
          mode: apiMode,
        });
      } else if (inputMode === "text") {
        if (!creatorNickname.trim()) {
          onNotify("请填写博主昵称");
          return;
        }
        if (rawText.trim().length < 20) {
          onNotify("请粘贴至少 1 篇口播逐字稿");
          return;
        }
        created = await startDisassemblyFromText({
          creator_nickname: creatorNickname.trim(),
          raw_text: rawText,
          profile_url: profileUrl.trim(),
          visibility: effectiveVisibility,
          mode: apiMode,
        });
      } else {
        if (!creatorNickname.trim()) {
          onNotify("请填写博主昵称");
          return;
        }
        if (!mediaFiles.length) {
          onNotify("请至少选择 1 个视频或音频文件");
          return;
        }
        created = await startDisassemblyFromMedia({
          creator_nickname: creatorNickname.trim(),
          profile_url: profileUrl.trim(),
          visibility: effectiveVisibility,
          mode: apiMode,
          files: mediaFiles,
        });
      }
      setJobs(prev => [created, ...prev.filter(j => j.job_id !== created.job_id)]);
      setSelectedJobId(created.job_id);
      setRawText("");
      setMediaFiles([]);
      setShowSettings(false);
      setShowManualSources(false);
      onNotify(`已开始拆解：${created.creator_nickname}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "启动拆解失败");
    } finally {
      setSubmitting(false);
    }
  }

  async function handlePublish() {
    if (!selectedJob || publishing) return;
    if (!editDisplayName.trim()) {
      onNotify("请填写风格名称");
      return;
    }
    if (!editForbidden.length) {
      onNotify("避讳词至少保留 1 个原博主名称");
      return;
    }
    if (editArchIds.length < 3) {
      onNotify("至少需要勾选 3 套叙事架构");
      return;
    }
    setPublishing(true);
    try {
      const existingOwned = stylePacks.some(p => p.pack_id === editPackId.trim().toLowerCase() && !p.is_default);
      const res = await publishDisassemblyJob(selectedJob.job_id, {
        pack_id: editPackId.trim().toLowerCase(),
        display_name: editDisplayName.trim(),
        public_persona_label: editPublicLabel.trim(),
        archetype: editArchetype,
        visibility: isAdmin ? editVisibility : "personal",
        notes: editNotes.trim(),
        forbidden_identity_terms: editForbidden,
        selected_architecture_ids: editArchIds,
        overwrite: selectedJob.status === "published" || existingOwned,
      });
      setJobs(prev => prev.map(j => j.job_id === res.job.job_id ? res.job : j));
      await onStylePacksChanged();
      const scopeLabel = res.style_pack.visibility === "shared" ? "团队共享知识库" : "我的知识库";
      onNotify(`已保存到「${scopeLabel}」，可直接用于写稿`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存失败");
    } finally {
      setPublishing(false);
    }
  }

  async function handleOpenHandbook(packId: string) {
    setLoadingHandbook(true);
    try {
      const detail = await readCreatorHandbook(packId);
      setHandbookModal(detail);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "读取手册失败");
    } finally {
      setLoadingHandbook(false);
    }
  }

  function downloadHandbookMarkdown(detail: CreatorHandbookDetail) {
    const blob = new Blob([detail.markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = (detail.display_name.split("｜")[0].trim() || detail.pack_id) + "_拆解手册.md";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    onNotify("已导出手册");
  }

  async function handleDeleteJob(jobId: string) {
    try {
      await deleteDisassemblyJob(jobId);
      setJobs(prev => {
        const next = prev.filter(j => j.job_id !== jobId);
        if (selectedJobId === jobId) setSelectedJobId(next[0]?.job_id || "");
        return next;
      });
      onNotify("已删除记录");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "删除失败");
    }
  }

  async function handleDeleteLivePack(pack: StylePackMeta) {
    if (pack.is_default || pack.pack_id === "xiaolin") return;
    if (!window.confirm(`确定删除「${pack.display_name}」吗？`)) return;
    try {
      await deleteStylePack(pack.pack_id);
      await onStylePacksChanged();
      onNotify(`已删除「${pack.display_name}」`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "删除失败");
    }
  }

  function addForbiddenTerm() {
    const cleaned = newForbiddenInput.trim();
    if (!cleaned) return;
    if (!editForbidden.includes(cleaned)) {
      setEditForbidden(prev => [...prev, cleaned]);
    }
    setNewForbiddenInput("");
  }

  const settingsSummary = `${sortBy === "likes" ? "按点赞" : "按热度"} · 前 ${resolvedReadLimit} 条${isAdmin && saveVisibility === "shared" ? " · 团队共享" : ""}`;

  return (
    <div className={embedded ? "wb-disassembly-embedded" : "wb-content wb-disassembly-page"}>
      {/* 1. 极简输入卡：一行贴链接 + 主按钮，设置项与备用入口默认收起 */}
      <article className="wb-disassembly-card">
        {inputMode === "url" && (
          <div className="wb-disassembly-url-row">
            <div className="wb-disassembly-url-input-wrap">
              <Link2 size={16} style={{ color: "var(--text-muted)", flex: "none" }} />
              <input
                placeholder="粘贴小红书或抖音博主主页链接…"
                value={profileUrl}
                onChange={e => setProfileUrl(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter") void handleStartDisassembly(); }}
              />
              {profileUrl && (
                <button type="button" className="wb-icon-btn" aria-label="清空链接" onClick={() => setProfileUrl("")}>
                  <X size={14} />
                </button>
              )}
            </div>
            <button
              type="button"
              className="wb-primary"
              style={{ flex: "none", whiteSpace: "nowrap" }}
              disabled={submitting || !profileUrl.trim()}
              onClick={() => void handleStartDisassembly()}
            >
              {submitting ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <Sparkles size={15} />}
              {submitting ? "正在启动…" : "开始拆解"}
            </button>
          </div>
        )}

        {/* 收起态的一行精简操作条 */}
        <div className="wb-disassembly-subbar">
          {inputMode === "url" ? (
            <button
              type="button"
              className="wb-disassembly-toggle-btn"
              aria-expanded={showSettings}
              onClick={() => { setShowSettings(v => !v); setShowManualSources(false); }}
            >
              <Settings2 size={14} />
              <span>读取设置：{settingsSummary}</span>
              {showSettings ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
            </button>
          ) : (
            <button
              type="button"
              className="wb-disassembly-toggle-btn"
              onClick={() => { setShowManualSources(false); setInputMode("url"); }}
            >
              <Link2 size={14} />
              <span>返回粘贴主页链接</span>
            </button>
          )}

          <button
            type="button"
            className="wb-disassembly-toggle-btn"
            aria-expanded={showManualSources}
            onClick={() => {
              if (showManualSources) {
                setShowManualSources(false);
                setInputMode("url");
              } else {
                setShowManualSources(true);
                setShowSettings(false);
                setInputMode("text");
              }
            }}
          >
            <span>{showManualSources ? "收起手动导入" : "或 粘贴逐字稿 / 上传视频"}</span>
            {showManualSources ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          </button>
        </div>

        {/* 展开：读取设置（默认收起） */}
        {inputMode === "url" && showSettings && (
          <div className="wb-disassembly-collapse-panel">
            <div className="wb-disassembly-control-group">
              <span className="wb-style-pack-bar-label">读取条数</span>
              <div className="wb-chips">
                {LIMIT_PRESETS.map(num => (
                  <button key={num} type="button" className="wb-chip" aria-pressed={resolvedReadLimit === num}
                    onClick={() => { setReadLimit(num); setCustomLimitInput(String(num)); }}>
                    {num} 条
                  </button>
                ))}
                <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5, color: "var(--text-secondary)" }}>
                  <span>自定义</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    aria-label="自定义读取作品条数"
                    placeholder="1-100"
                    value={customLimitInput}
                    onChange={e => {
                      const digits = e.target.value.replace(/\D+/g, "").slice(0, 3);
                      setCustomLimitInput(digits);
                      const n = Number.parseInt(digits, 10);
                      if (Number.isFinite(n) && n >= 1 && n <= 100) {
                        setReadLimit(n);
                      }
                    }}
                    onBlur={() => {
                      const n = Number.parseInt(customLimitInput, 10);
                      const clamped = Number.isFinite(n) ? Math.max(1, Math.min(100, n)) : 20;
                      setReadLimit(clamped);
                      setCustomLimitInput(String(clamped));
                    }}
                    className="wb-field"
                    style={{ width: 64, padding: "4px 8px", textAlign: "center" }}
                  />
                  <span>条</span>
                </label>
              </div>
            </div>

            <div className="wb-disassembly-control-group">
              <span className="wb-style-pack-bar-label">排序方式</span>
              <div className="wb-chips">
                <button type="button" className="wb-chip" aria-pressed={sortBy === "likes"} onClick={() => setSortBy("likes")}>
                  按点赞量
                </button>
                <button type="button" className="wb-chip" aria-pressed={sortBy === "engagement"} onClick={() => setSortBy("engagement")}>
                  按综合热度
                </button>
              </div>
            </div>

            {isAdmin && (
              <div className="wb-disassembly-control-group">
                <span className="wb-style-pack-bar-label">默认可见</span>
                <div className="wb-chips">
                  <button type="button" className="wb-chip" aria-pressed={saveVisibility === "personal"}
                    onClick={() => setSaveVisibility("personal")}>
                    仅自己可见
                  </button>
                  <button type="button" className="wb-chip" aria-pressed={saveVisibility === "shared"}
                    onClick={() => setSaveVisibility("shared")}>
                    团队共享
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* 展开：手动粘贴逐字稿 / 上传本地音视频（默认收起） */}
        {showManualSources && (
          <div className="wb-disassembly-collapse-panel">
            <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
              <div className="wb-batch-tabs" role="tablist" aria-label="选择导入方式">
                <button type="button" role="tab" className="wb-batch-tab" aria-selected={inputMode === "text"} onClick={() => setInputMode("text")}>
                  <FileText size={14} /> 粘贴逐字稿
                </button>
                <button type="button" role="tab" className="wb-batch-tab" aria-selected={inputMode === "media"} onClick={() => setInputMode("media")}>
                  <Video size={14} /> 上传音视频
                </button>
              </div>
              {inputMode === "text" && (
                <label className="wb-chip" style={{ cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 5 }}>
                  <FileJson size={13} /> 导入文件
                  <input type="file" accept=".json,.txt,.md" hidden onChange={e => void handleJsonFileImport(e.target.files?.[0] || null)} />
                </label>
              )}
            </div>

            <div className="wb-disassembly-form-grid">
              <label className="wb-disassembly-field">
                <span>博主昵称 *</span>
                <input className="wb-field" placeholder="输入博主名称" value={creatorNickname}
                  onChange={e => setCreatorNickname(e.target.value)} />
              </label>
              <label className="wb-disassembly-field">
                <span>主页链接（选填）</span>
                <input className="wb-field" placeholder="https://..." value={profileUrl} onChange={e => setProfileUrl(e.target.value)} />
              </label>
            </div>

            {inputMode === "text" ? (
              <textarea className="wb-field wb-disassembly-textarea" rows={5} value={rawText}
                placeholder={"多篇内容请用 === 标题 === 分隔粘贴…"}
                onChange={e => setRawText(e.target.value)} />
            ) : (
              <label className="wb-disassembly-dropzone">
                <Upload size={18} />
                <span>{mediaFiles.length ? `已选 ${mediaFiles.length} 个文件（点击重选）` : "点击选择本地视频或音频文件"}</span>
                <input type="file" multiple accept=".mp4,.mov,.mkv,.flv,.webm,.mp3,.m4a,.wav,.aac,.ogg" hidden
                  onChange={e => setMediaFiles(Array.from(e.target.files || []))} />
              </label>
            )}

            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <button type="button" className="wb-primary" disabled={submitting} onClick={() => void handleStartDisassembly()}>
                {submitting ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <Sparkles size={15} />}
                {submitting ? "正在启动…" : "开始拆解"}
              </button>
            </div>
          </div>
        )}
      </article>

      {/* 2. 拆解任务切换胶囊栏（仅在有记录时出现，不占左侧整栏） */}
      {jobs.length > 0 && (
        <div className="wb-disassembly-task-strip" aria-label="拆解记录">
          {jobs.map(job => {
            const active = selectedJob?.job_id === job.job_id;
            const dotStatus = job.status === "published" ? "done" : job.status === "error" ? "error" : isRunningStatus(job.status) ? "running" : "done";
            return (
              <div
                key={job.job_id}
                role="button"
                tabIndex={0}
                className="wb-disassembly-task-pill"
                data-active={active}
                onClick={() => setSelectedJobId(job.job_id)}
                onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelectedJobId(job.job_id); } }}
              >
                <span className="wb-disassembly-task-dot" data-status={dotStatus} />
                <span>{job.creator_nickname || "拆解任务"}</span>
                <span style={{ fontSize: 11.5, color: "var(--text-muted)", fontWeight: 400 }}>{STATUS_LABELS[job.status]}</span>
                <button
                  type="button"
                  aria-label="删除记录"
                  style={{ border: 0, background: "transparent", padding: 0, marginLeft: 2, display: "inline-flex", color: "var(--text-muted)", cursor: "pointer" }}
                  onClick={e => { e.stopPropagation(); void handleDeleteJob(job.job_id); }}
                >
                  <X size={12} />
                </button>
              </div>
            );
          })}
        </div>
      )}

      {/* 3. 当前拆解结果主卡片（单栏全宽，干净居中，核心一眼看懂，次要默认收起） */}
      {selectedJob && (
        <section className="wb-disassembly-card">
          <div className="wb-disassembly-card-head">
            <div style={{ minWidth: 0 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <strong style={{ fontSize: 16 }}>{selectedJob.creator_nickname}</strong>
                <span
                  className="wb-batch-stage-pill"
                  data-status={selectedJob.status === "published" ? "done" : selectedJob.status === "error" ? "error" : "running"}
                >
                  {isRunningStatus(selectedJob.status)
                    ? `${STATUS_LABELS[selectedJob.status]} · ${selectedJob.progress_percent}%`
                    : STATUS_LABELS[selectedJob.status]}
                </span>
              </div>
              {selectedJob.checkup ? (
                <div className="wb-disassembly-meta-pills">
                  <span className="wb-disassembly-meta-pill">{selectedJob.checkup.recommended_archetype_label}</span>
                  <span className="wb-disassembly-meta-pill">分析 {selectedJob.checkup.sample_selected} 篇高赞视频</span>
                  <span className="wb-disassembly-meta-pill">约 {selectedJob.checkup.median_chars} 字 / 篇</span>
                </div>
              ) : (
                <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 4 }}>
                  {RUNNING_HINTS[selectedJob.status]}
                </div>
              )}
            </div>

            {selectedJob.status === "published" && selectedJob.published_pack_id && (
              <div className="wb-chips">
                <button type="button" className="wb-chip" disabled={loadingHandbook}
                  onClick={() => void handleOpenHandbook(selectedJob.published_pack_id!)}>
                  <BookOpen size={13} /> 查看手册
                </button>
                {onUseStylePack && (
                  <button type="button" className="wb-primary" style={{ minHeight: 32, padding: "5px 14px" }}
                    onClick={() => onUseStylePack(selectedJob.published_pack_id!)}>
                    立即写稿 →
                  </button>
                )}
              </div>
            )}
          </div>

          {/* 仅在进行中或出错时显示 4 步进度条，完成后自动收起 */}
          {isRunningStatus(selectedJob.status) && (
            <div className="wb-micro-steps" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))", marginBottom: 4 }}>
              {resolvePipelineSteps(selectedJob).map(s => (
                <div key={s.label} className="wb-micro-step" data-state={s.state}>{s.label}</div>
              ))}
            </div>
          )}

          {selectedJob.error && (
            <div className="wb-safety-bar" data-state="alert" style={{ marginBottom: 12 }}>
              <div className="wb-safety-summary">
                <span style={{ color: "var(--status-error)", fontWeight: 500 }}>{selectedJob.error}</span>
              </div>
            </div>
          )}

          {selectedJob.checkup && selectedJob.draft_pack && (
            <div style={{ display: "grid", gap: 16 }}>
              {/* 核心：提炼出的口播结构卡片（直接可勾选，去掉冗余重复文案） */}
              <div className="wb-disassembly-field">
                <span style={{ fontWeight: 600, color: "var(--text-primary)", fontSize: 13.5 }}>
                  提炼的叙事架构（已选 {editArchIds.length} 套）
                </span>
                <div className="wb-style-pack-grid">
                  {selectedJob.draft_pack.patterns.architectures.map(arch => {
                    const checked = editArchIds.includes(arch.id);
                    return (
                      <button
                        key={arch.id}
                        type="button"
                        className="wb-style-pack-option"
                        aria-pressed={checked}
                        onClick={() => setEditArchIds(prev => prev.includes(arch.id) ? prev.filter(id => id !== arch.id) : [...prev, arch.id])}
                      >
                        <div className="wb-style-pack-option-top">
                          <strong>{arch.name}</strong>
                          <span className="wb-arch-check" aria-hidden="true">{checked && <Check size={12} />}</span>
                        </div>
                        <p className="wb-style-pack-option-desc">{arch.preview_summary || arch.stages.join(" → ")}</p>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 简洁保存栏：只需风格名称 + 一键保存 */}
              <div className="wb-disassembly-save-bar">
                <label className="wb-disassembly-field" style={{ flex: "1 1 220px" }}>
                  <span>风格名称</span>
                  <input className="wb-field" value={editDisplayName} onChange={e => setEditDisplayName(e.target.value)} />
                </label>

                {isAdmin && (
                  <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13, height: 38, color: "var(--text-secondary)", whiteSpace: "nowrap" }}>
                    <input type="checkbox" checked={editVisibility === "shared"}
                      onChange={e => setEditVisibility(e.target.checked ? "shared" : "personal")} />
                    团队共享
                  </label>
                )}

                <button
                  type="button"
                  className="wb-primary"
                  style={{ flex: "none", whiteSpace: "nowrap" }}
                  disabled={publishing}
                  onClick={() => void handlePublish()}
                >
                  {publishing ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <CheckCircle2 size={15} />}
                  {selectedJob.status === "published" ? "保存修改" : "保存到我的知识库"}
                </button>
              </div>

              {/* 折叠详情区：默认全部收起，按需查看 */}
              <div style={{ display: "grid", gap: 8 }}>
                {/* 抽屉 1：开头钩子与常用口语 */}
                <div className="wb-disassembly-accordion">
                  <button type="button" className="wb-disassembly-accordion-trigger" aria-expanded={openHooks}
                    onClick={() => setOpenHooks(v => !v)}>
                    <span>开头钩子与常用口语（{(selectedJob.draft_pack.patterns.hooks || []).length} 个钩子 · {(selectedJob.draft_pack.oral_bank?.transition_slots || []).length} 组表达）</span>
                    {openHooks ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                  </button>
                  {openHooks && (
                    <div className="wb-disassembly-accordion-body">
                      <div className="wb-disassembly-two-col">
                        <div>
                          <strong style={{ display: "block", fontSize: 12.5, marginBottom: 6 }}>开头钩子</strong>
                          <ul style={{ margin: 0, paddingLeft: 16, fontSize: 12.5, lineHeight: 1.7, color: "var(--text-secondary)" }}>
                            {(selectedJob.draft_pack.patterns.hooks || []).map(h => (
                              <li key={h.id}><strong style={{ color: "var(--text-primary)" }}>{h.name}</strong>：{h.template}</li>
                            ))}
                          </ul>
                        </div>
                        <div>
                          <strong style={{ display: "block", fontSize: 12.5, marginBottom: 6 }}>常用口语衔接</strong>
                          <div style={{ display: "grid", gap: 6, fontSize: 12.5 }}>
                            {(selectedJob.draft_pack.oral_bank?.transition_slots || []).map(slot => (
                              <div key={slot.slot_id}>
                                <strong style={{ color: "var(--text-primary)" }}>{slot.name}：</strong>
                                <span style={{ color: "var(--text-secondary)" }}>{slot.phrases.join(" / ")}</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                {/* 抽屉 2：已分析的高赞视频 */}
                {selectedJob.checkup.selected_samples && selectedJob.checkup.selected_samples.length > 0 && (
                  <div className="wb-disassembly-accordion">
                    <button type="button" className="wb-disassembly-accordion-trigger" aria-expanded={openSamples}
                      onClick={() => setOpenSamples(v => !v)}>
                      <span>已分析的高赞视频（{selectedJob.checkup.selected_samples.length} 篇）</span>
                      {openSamples ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                    </button>
                    {openSamples && (
                      <div className="wb-disassembly-accordion-body">
                        <div style={{ display: "grid", gap: 6, fontSize: 12.5 }}>
                          {selectedJob.checkup.selected_samples.map((s, idx) => (
                            <div key={s.note_id} style={{ display: "flex", justifyContent: "space-between", gap: 12, minWidth: 0 }}>
                              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "var(--text-primary)" }}>
                                {idx + 1}. {s.title}
                              </span>
                              <span style={{ color: "var(--text-muted)", flex: "none", fontFamily: "var(--font-mono)", fontSize: 12 }}>
                                ♥ {s.like_count.toLocaleString()} · {s.char_count} 字
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* 抽屉 3：口播示范稿预览 */}
                {selectedJob.draft_pack.golden_anchors?.anchors && selectedJob.draft_pack.golden_anchors.anchors.length > 0 && (
                  <div className="wb-disassembly-accordion">
                    <button type="button" className="wb-disassembly-accordion-trigger" aria-expanded={openAnchors}
                      onClick={() => setOpenAnchors(v => !v)}>
                      <span>口播示范稿预览（{selectedJob.draft_pack.golden_anchors.anchors.length} 篇）</span>
                      {openAnchors ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                    </button>
                    {openAnchors && (
                      <div className="wb-disassembly-accordion-body">
                        {selectedJob.draft_pack.golden_anchors.anchors.map(a => (
                          <div key={a.anchor_id} style={{ padding: 12, background: "var(--bg-input)", borderRadius: 8 }}>
                            <strong style={{ display: "block", marginBottom: 6, fontSize: 13 }}>《{a.title}》</strong>
                            <p style={{ margin: 0, whiteSpace: "pre-wrap", fontSize: 12.5, lineHeight: 1.75, color: "var(--text-secondary)" }}>{a.body}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* 抽屉 4：更多自定义设置（内容类型、避讳词、风格说明；空合规项不展示） */}
                <div className="wb-disassembly-accordion">
                  <button type="button" className="wb-disassembly-accordion-trigger" aria-expanded={openAdvanced}
                    onClick={() => setOpenAdvanced(v => !v)}>
                    <span>更多自定义设置（类型、避讳词、简介）</span>
                    {openAdvanced ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                  </button>
                  {openAdvanced && (
                    <div className="wb-disassembly-accordion-body">
                      <div className="wb-disassembly-form-grid">
                        <label className="wb-disassembly-field">
                          <span>内容类型</span>
                          <select className="wb-field" value={editArchetype}
                            onChange={e => setEditArchetype(e.target.value as StylePackMeta["archetype"])}>
                            {ARCHETYPE_OPTIONS.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}
                          </select>
                        </label>
                        <label className="wb-disassembly-field">
                          <span>风格标签</span>
                          <input className="wb-field" value={editPublicLabel} onChange={e => setEditPublicLabel(e.target.value)} />
                        </label>
                      </div>

                      <label className="wb-disassembly-field">
                        <span>风格简介</span>
                        <input className="wb-field" value={editNotes} onChange={e => setEditNotes(e.target.value)} />
                      </label>

                      <div className="wb-disassembly-field">
                        <span>写稿避讳词（避免出现原博主名字或口头禅）</span>
                        <div className="wb-chips" style={{ marginBottom: 4 }}>
                          {editForbidden.map(term => (
                            <span key={term} className="wb-safety-tag" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              {term}
                              <button type="button" aria-label={`移除 ${term}`}
                                style={{ border: 0, background: "transparent", cursor: "pointer", padding: 0, color: "inherit" }}
                                onClick={() => setEditForbidden(prev => prev.filter(t => t !== term))}>
                                <X size={12} />
                              </button>
                            </span>
                          ))}
                        </div>
                        <div style={{ display: "flex", gap: 8 }}>
                          <input className="wb-field" style={{ flex: 1 }} placeholder="输入需要回避的词，回车添加" value={newForbiddenInput}
                            onChange={e => setNewForbiddenInput(e.target.value)}
                            onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); addForbiddenTerm(); } }} />
                          <button type="button" className="wb-chip" style={{ whiteSpace: "nowrap", flex: "none" }} onClick={addForbiddenTerm}>
                            <Plus size={13} /> 添加
                          </button>
                        </div>
                      </div>

                      {selectedJob.checkup.stripped_risk_findings.length > 0 && (
                        <div style={{ fontSize: 12.5, color: "var(--status-error)" }}>
                          已自动过滤违规表述：{selectedJob.checkup.stripped_risk_findings.map(f => `「${f.matched_text}」`).join("、")}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </section>
      )}

      {/* 4. 已保存的博主风格（默认收起，保持页面极简） */}
      <div className="wb-disassembly-accordion">
        <button type="button" className="wb-disassembly-accordion-trigger" aria-expanded={openSavedPacks}
          onClick={() => setOpenSavedPacks(v => !v)}>
          <span>已保存的博主风格（{stylePacks.length} 套）</span>
          {openSavedPacks ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
        </button>
        {openSavedPacks && (
          <div className="wb-disassembly-accordion-body">
            <div className="wb-style-pack-grid">
              {stylePacks.map(pack => {
                const isPersonal = pack.visibility === "personal";
                const canDelete = !pack.is_default && (isAdmin || isPersonal);
                return (
                  <div key={pack.pack_id} className="wb-style-pack-option" style={{ cursor: "default" }}>
                    <div className="wb-style-pack-option-top">
                      <strong>{pack.display_name}</strong>
                      <span className="wb-arch-badge">{isPersonal ? "私有" : "共享"}</span>
                    </div>
                    <div className="wb-style-pack-option-meta">
                      <span>{pack.archetype_label}</span>
                      <span>·</span>
                      <span>{pack.length_policy.target_min_chars}–{pack.length_policy.target_max_chars} 字</span>
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 6, marginTop: 4 }}>
                      <div className="wb-chips">
                        <button type="button" className="wb-rewrite" style={{ marginTop: 0 }} disabled={loadingHandbook}
                          onClick={() => void handleOpenHandbook(pack.pack_id)}>
                          查看手册
                        </button>
                        {onUseStylePack && (
                          <button type="button" className="wb-rewrite" style={{ marginTop: 0 }}
                            onClick={() => onUseStylePack(pack.pack_id)}>
                            去写稿 →
                          </button>
                        )}
                      </div>
                      {canDelete && (
                        <button type="button" className="wb-rewrite" style={{ marginTop: 0, color: "var(--status-error)" }}
                          onClick={() => void handleDeleteLivePack(pack)}>
                          删除
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* 完整拆解手册抽屉弹窗 */}
      {handbookModal && (
        <dialog ref={handbookDialogRef} className="wb-dialog wb-drawer" aria-label={handbookModal.display_name}
          style={{ margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", width: "min(680px, 94vw)", borderRadius: 0 }}
          onCancel={() => setHandbookModal(null)}
          onClick={event => { if (event.target === event.currentTarget) setHandbookModal(null); }}>
          <header className="wb-recent-head">
            <span>{handbookModal.display_name} · 拆解手册</span>
            <div className="wb-chips">
              <button type="button" className="wb-chip" onClick={() => downloadHandbookMarkdown(handbookModal)}>
                <Download size={13} /> 导出
              </button>
              <button type="button" className="wb-icon-btn" aria-label="关闭" onClick={() => setHandbookModal(null)}>×</button>
            </div>
          </header>
          <pre style={{
            whiteSpace: "pre-wrap", fontFamily: "var(--font-sans)", fontSize: 13.5, lineHeight: 1.75,
            background: "var(--bg-input)", padding: 16, borderRadius: 10, border: "1px solid var(--border-hairline)",
            overflowY: "auto", maxHeight: "calc(100dvh - 110px)", margin: "12px 0 0",
          }}>
            {handbookModal.markdown}
          </pre>
        </dialog>
      )}
    </div>
  );
}
