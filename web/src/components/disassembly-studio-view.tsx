"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle, BookOpen, Check, CheckCircle2, ChevronDown, ChevronUp, Cpu,
  Download, FileJson, FileText, Link2, Loader2, Plus, RefreshCw, Sparkles,
  Trash2, Upload, Video, X,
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
  queued: "排队中",
  collecting: "主页按点赞采集中",
  transcribing: "FunASR 语音转写中",
  diagnosing: "Skill 原型诊断中",
  extracting: "Skill 精拆骨架中",
  awaiting_confirmation: "待确认入库",
  published: "已存入知识库",
  error: "执行失败",
};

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
    { label: "01 主页按点赞采集", state: job.source_adapter === "socialdatax" ? stateOf(0) : "done" as const },
    { label: "02 FunASR 单队列转写", state: stateOf(1) },
    { label: "03 Skill 原型诊断", state: stateOf(2) },
    { label: "04 Skill 四维精拆", state: stateOf(3) },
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
  const [showManualSources, setShowManualSources] = useState(false);

  // URL mode fields (primary UX)
  const [profileUrl, setProfileUrl] = useState("");
  const [creatorNickname, setCreatorNickname] = useState("");
  const [readLimit, setReadLimit] = useState<number>(20);
  const [customLimitActive, setCustomLimitActive] = useState(false);
  const [customLimitInput, setCustomLimitInput] = useState("20");
  const [sortBy, setSortBy] = useState<"likes" | "engagement">("likes");
  const [saveVisibility, setSaveVisibility] = useState<"personal" | "shared">("personal");

  const resolvedReadLimit = Math.max(1, Math.min(100, Number(customLimitActive ? customLimitInput : readLimit) || readLimit || 20));

  // Manual fallback fields
  const [rawText, setRawText] = useState("");
  const [mediaFiles, setMediaFiles] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);

  // Jobs & queue state
  const [jobs, setJobs] = useState<DisassemblyJobRecord[]>([]);
  const [asrQueue, setAsrQueue] = useState<{ max_workers: number; pending_tasks: number; cached_transcripts: number } | null>(null);
  const [socialDataXReady, setSocialDataXReady] = useState(false);
  const [loadingJobs, setLoadingJobs] = useState(true);
  const [selectedJobId, setSelectedJobId] = useState<string>("");

  // HITL editable confirmation state
  const [editPackId, setEditPackId] = useState("");
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editPublicLabel, setEditPublicLabel] = useState("");
  const [editArchetype, setEditArchetype] = useState<StylePackMeta["archetype"]>("short_sharp_pain");
  const [editVisibility, setEditVisibility] = useState<"personal" | "shared">("personal");
  const [editNotes, setEditNotes] = useState("");
  const [editForbidden, setEditForbidden] = useState<string[]>([]);
  const [newForbiddenInput, setNewForbiddenInput] = useState("");
  const [editArchIds, setEditArchIds] = useState<string[]>([]);
  const [overwriteExisting, setOverwriteExisting] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [showAnchorsPreview, setShowAnchorsPreview] = useState(false);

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
      setAsrQueue(res.asr_queue);
      setSocialDataXReady(Boolean(res.socialdatax_configured));
      setSelectedJobId(prev => prev || res.jobs[0]?.job_id || "");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载拆解任务列表失败");
    } finally {
      setLoadingJobs(false);
    }
  }, [onNotify]);

  useEffect(() => {
    void syncJobs();
  }, [syncJobs]);

  const selectedJob = jobs.find(j => j.job_id === selectedJobId) || jobs[0] || null;
  const hasRunningJob = jobs.some(j => ["queued", "collecting", "transcribing", "diagnosing", "extracting"].includes(j.status));

  useEffect(() => {
    if (!hasRunningJob) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const runningIds = jobs
          .filter(j => ["queued", "collecting", "transcribing", "diagnosing", "extracting"].includes(j.status))
          .map(j => j.job_id);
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
    setOverwriteExisting(false);
    setShowAnchorsPreview(false);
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
      onNotify(`已导入文件：${file.name}`);
    } catch {
      onNotify("读取文件失败，请确认文件为 UTF-8 文本或 JSON");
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
          onNotify("请填写对标博主昵称");
          return;
        }
        if (rawText.trim().length < 20) {
          onNotify("请粘贴至少 1 篇口播逐字稿或标准采集包 JSON");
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
          onNotify("请填写对标博主昵称");
          return;
        }
        if (!mediaFiles.length) {
          onNotify("请至少选择 1 个本地视频或音频文件");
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
      onNotify(`已启动自动拆解：${created.creator_nickname}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "启动拆解任务失败");
    } finally {
      setSubmitting(false);
    }
  }

  async function handlePublish() {
    if (!selectedJob || publishing) return;
    if (!editForbidden.length) {
      onNotify("防串台禁词表至少需要保留 1 个原博主标识词");
      return;
    }
    if (editArchIds.length < 3) {
      onNotify("至少需要保留 3 套主干叙事架构");
      return;
    }
    setPublishing(true);
    try {
      const res = await publishDisassemblyJob(selectedJob.job_id, {
        pack_id: editPackId.trim().toLowerCase(),
        display_name: editDisplayName.trim(),
        public_persona_label: editPublicLabel.trim(),
        archetype: editArchetype,
        visibility: isAdmin ? editVisibility : "personal",
        notes: editNotes.trim(),
        forbidden_identity_terms: editForbidden,
        selected_architecture_ids: editArchIds,
        overwrite: overwriteExisting,
      });
      setJobs(prev => prev.map(j => j.job_id === res.job.job_id ? res.job : j));
      await onStylePacksChanged();
      const scopeLabel = res.style_pack.visibility === "shared" ? "全团队共享知识库" : "我的个人知识库";
      onNotify(`已确认并保存至「${scopeLabel}」，可立即切回写口播稿使用！`);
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
      onNotify(err instanceof Error ? err.message : "读取架构手册失败");
    } finally {
      setLoadingHandbook(false);
    }
  }

  function downloadHandbookMarkdown(detail: CreatorHandbookDetail) {
    const blob = new Blob([detail.markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = (detail.display_name.split("｜")[0].trim() || detail.pack_id) + "_架构拆解手册.md";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    onNotify("已导出架构拆解手册 (.md)");
  }

  async function handleDeleteJob(jobId: string) {
    try {
      await deleteDisassemblyJob(jobId);
      setJobs(prev => {
        const next = prev.filter(j => j.job_id !== jobId);
        if (selectedJobId === jobId) setSelectedJobId(next[0]?.job_id || "");
        return next;
      });
      onNotify("已删除该拆解记录");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "删除失败");
    }
  }

  async function handleDeleteLivePack(pack: StylePackMeta) {
    if (pack.is_default || pack.pack_id === "xiaolin") return;
    if (!window.confirm(`确定删除风格包「${pack.display_name}」及其知识库架构手册吗？`)) return;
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

  return (
    <div className={embedded ? "wb-disassembly-embedded" : "wb-content wb-disassembly-page"}>
      {/* 主输入卡片（贴主页链接 + 设读取条数 + 按点赞降序） */}
      <article className="wb-disassembly-card">
        <div className="wb-disassembly-card-head">
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <strong style={{ fontSize: 15 }}>一键拆解对标博主（锁定单人口播稿）</strong>
            <span className="wb-arch-badge">Skill 100% 同源驱动</span>
            <span className="wb-arch-badge" style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <Cpu size={12} />
              FunASR 队列：{asrQueue ? (asrQueue.pending_tasks ? `排队 ${asrQueue.pending_tasks}` : `空闲 · 缓存 ${asrQueue.cached_transcripts} 条`) : "就绪"}
            </span>
          </div>
          <div className="wb-chips">
            <span className="wb-arch-badge" style={{ color: socialDataXReady ? "var(--status-success)" : "var(--status-waiting)" }}>
              {socialDataXReady ? "● 链接自动采集已就绪" : "○ 未配置 SocialDataX Key"}
            </span>
            <button type="button" className="wb-chip" onClick={() => void syncJobs()}>
              <RefreshCw size={12} /> 刷新
            </button>
          </div>
        </div>

        {/* 主链接输入模式 */}
        {inputMode === "url" && (
          <div style={{ display: "grid", gap: 12 }}>
            <div className="wb-disassembly-field">
              <span>粘贴小红书或抖音博主主页链接（支持直接粘贴手机端分享文案，自动识别平台并按点赞量从高到低抓取）</span>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <Link2 size={16} style={{ color: "var(--text-muted)", flex: "none" }} />
                <input
                  className="wb-field"
                  style={{ flex: 1 }}
                  placeholder="https://www.xiaohongshu.com/user/profile/... 或 https://www.douyin.com/user/..."
                  value={profileUrl}
                  onChange={e => setProfileUrl(e.target.value)}
                />
              </div>
            </div>

            <div className="wb-disassembly-controls-bar">
              <div className="wb-disassembly-control-group">
                <span className="wb-style-pack-bar-label">读取作品条数</span>
                <div className="wb-chips">
                  {LIMIT_PRESETS.map(num => (
                    <button key={num} type="button" className="wb-chip" aria-pressed={!customLimitActive && readLimit === num}
                      onClick={() => { setCustomLimitActive(false); setReadLimit(num); setCustomLimitInput(String(num)); }}>
                      {num} 条
                    </button>
                  ))}
                  <button type="button" className="wb-chip" aria-pressed={customLimitActive}
                    onClick={() => setCustomLimitActive(true)}>
                    自定义条数
                  </button>
                  {customLimitActive && (
                    <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5, color: "var(--text-secondary)" }}>
                      <input
                        autoFocus
                        type="number"
                        aria-label="自定义读取作品条数"
                        min={1}
                        max={100}
                        placeholder="1–100"
                        value={customLimitInput}
                        onChange={e => {
                          const v = e.target.value;
                          setCustomLimitInput(v);
                          const parsed = Number(v);
                          if (Number.isFinite(parsed) && parsed >= 1 && parsed <= 100) {
                            setReadLimit(Math.floor(parsed));
                          }
                        }}
                        onBlur={() => {
                          const clamped = Math.max(1, Math.min(100, Math.floor(Number(customLimitInput) || 20)));
                          setReadLimit(clamped);
                          setCustomLimitInput(String(clamped));
                        }}
                        className="wb-field"
                        style={{ width: 76, padding: "4px 8px", textAlign: "center" }}
                      />
                      <span>条（支持 1–100 条）</span>
                    </label>
                  )}
                </div>
              </div>

              <div className="wb-disassembly-control-group">
                <span className="wb-style-pack-bar-label">排序方式</span>
                <div className="wb-chips">
                  <button type="button" className="wb-chip" aria-pressed={sortBy === "likes"} onClick={() => setSortBy("likes")}>
                    按点赞量依次读取
                  </button>
                  <button type="button" className="wb-chip" aria-pressed={sortBy === "engagement"} onClick={() => setSortBy("engagement")}>
                    综合热度（赞+藏×2）
                  </button>
                </div>
              </div>

              <div className="wb-disassembly-control-group">
                <span className="wb-style-pack-bar-label">保存归属</span>
                {isAdmin ? (
                  <div className="wb-chips">
                    <button type="button" className="wb-chip" aria-pressed={saveVisibility === "personal"}
                      onClick={() => setSaveVisibility("personal")}>
                      仅自己可见（个人知识库）
                    </button>
                    <button type="button" className="wb-chip" aria-pressed={saveVisibility === "shared"}
                      onClick={() => setSaveVisibility("shared")}>
                      设为全团队共享
                    </button>
                  </div>
                ) : (
                  <span className="wb-arch-badge">仅自己可见（保存到我的知识库）</span>
                )}
              </div>
            </div>
          </div>
        )}

        {/* 折叠备用模式：手动逐字稿 / 本地上传音视频 */}
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px dashed var(--border-hairline)" }}>
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
            <button type="button" className="wb-rewrite" style={{ marginTop: 0, display: "inline-flex", alignItems: "center", gap: 5 }}
              onClick={() => {
                if (showManualSources) {
                  setShowManualSources(false);
                  setInputMode("url");
                } else {
                  setShowManualSources(true);
                  setInputMode("text");
                }
              }}>
              {showManualSources ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
              {showManualSources ? "切回「粘贴博主主页链接」自动抓取" : "备用入口：手动粘贴逐字稿 / 上传本地音视频"}
            </button>

            <button type="button" className="wb-primary" disabled={submitting} onClick={() => void handleStartDisassembly()}>
              {submitting ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <Sparkles size={15} />}
              {submitting ? "正在启动拆解流程…" : (inputMode === "url" ? `按点赞读取 Top ${resolvedReadLimit} 条并一键拆解 →` : "开始一键拆解 →")}
            </button>
          </div>

          {showManualSources && (
            <div style={{ marginTop: 14, display: "grid", gap: 12 }}>
              <div className="wb-batch-tabs" role="tablist" aria-label="选择备用导入方式">
                <button type="button" role="tab" className="wb-batch-tab" aria-selected={inputMode === "text"} onClick={() => setInputMode("text")}>
                  <FileText size={14} /> 粘贴逐字稿 / 采集包 JSON
                </button>
                <button type="button" role="tab" className="wb-batch-tab" aria-selected={inputMode === "media"} onClick={() => setInputMode("media")}>
                  <Video size={14} /> 上传本地音视频（FunASR）
                </button>
              </div>
              <div className="wb-disassembly-form-grid">
                <label className="wb-disassembly-field">
                  <span>对标博主昵称 *</span>
                  <input className="wb-field" placeholder="例如：板儿姐聊电车 / 许阿赛律师" value={creatorNickname}
                    onChange={e => setCreatorNickname(e.target.value)} />
                </label>
                <label className="wb-disassembly-field">
                  <span>主页链接（选填）</span>
                  <input className="wb-field" placeholder="https://..." value={profileUrl} onChange={e => setProfileUrl(e.target.value)} />
                </label>
              </div>

              {inputMode === "text" ? (
                <div className="wb-disassembly-field">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span>口播逐字稿（多篇用 <code>=== 标题 ===</code> 分隔，或直接粘贴标准 JSON）</span>
                    <label className="wb-chip" style={{ cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 5 }}>
                      <FileJson size={13} /> 导入 JSON / TXT
                      <input type="file" accept=".json,.txt,.md" hidden onChange={e => void handleJsonFileImport(e.target.files?.[0] || null)} />
                    </label>
                  </div>
                  <textarea className="wb-field wb-disassembly-textarea" rows={6} value={rawText}
                    placeholder={"=== 样本标题 1 ===\n粘贴第一篇真实口播逐字稿...\n\n=== 样本标题 2 ===\n粘贴第二篇真实口播逐字稿..."}
                    onChange={e => setRawText(e.target.value)} />
                </div>
              ) : (
                <div className="wb-disassembly-field">
                  <label className="wb-disassembly-dropzone">
                    <Upload size={18} />
                    <span>{mediaFiles.length ? `已选择 ${mediaFiles.length} 个音视频文件（点击重选）` : "点击选择本地口播视频/音频文件（RTX 3080 FunASR 自动转写）"}</span>
                    <input type="file" multiple accept=".mp4,.mov,.mkv,.flv,.webm,.mp3,.m4a,.wav,.aac,.ogg" hidden
                      onChange={e => setMediaFiles(Array.from(e.target.files || []))} />
                  </label>
                </div>
              )}
            </div>
          )}
        </div>
      </article>

      {/* 任务队列 + 核心结构全景与确认入库区 */}
      <div className="wb-disassembly-workspace">
        <aside className="wb-disassembly-card">
          <div className="wb-disassembly-card-head">
            <strong>我的拆解任务（{jobs.length}）</strong>
          </div>
          {loadingJobs ? (
            <p className="wb-empty">正在加载…</p>
          ) : !jobs.length ? (
            <p className="wb-empty">粘贴博主主页链接并点击一键拆解，即可在此查看实时进度与核心架构。</p>
          ) : (
            <div className="wb-disassembly-job-list">
              {jobs.map(job => (
                <div key={job.job_id}
                  className="wb-disassembly-job-item"
                  data-active={selectedJob?.job_id === job.job_id}
                  onClick={() => setSelectedJobId(job.job_id)}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                    <strong>{job.creator_nickname || job.job_id}</strong>
                    <span className="wb-batch-stage-pill"
                      data-status={job.status === "published" ? "done" : job.status === "error" ? "error" : "running"}>
                      {STATUS_LABELS[job.status]}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>{job.stage}</div>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 6, fontSize: 11.5, color: "var(--text-muted)" }}>
                    <span>{job.requested_limit ? `Top ${job.requested_limit}` : ""} · {new Date(job.created_at).toLocaleString("zh-CN")}</span>
                    <button type="button" className="wb-icon-btn" aria-label="删除任务"
                      onClick={e => { e.stopPropagation(); void handleDeleteJob(job.job_id); }}>
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </aside>

        <section className="wb-disassembly-card">
          {!selectedJob ? (
            <div className="wb-empty" style={{ padding: "48px 16px" }}>
              发起拆解后，这里将完整展示该博主的**原型体检、高赞读取明细、钩子公式、承接桥、3–5 套主干架构与口语词库**，确认后一键存入你的知识库。
            </div>
          ) : (
            <>
              <div className="wb-disassembly-card-head">
                <div>
                  <strong>{selectedJob.creator_nickname} · 核心结构拆解报告</strong>
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>{selectedJob.stage}</div>
                </div>
                <span className="wb-batch-stage-pill"
                  data-status={selectedJob.status === "published" ? "done" : selectedJob.status === "error" ? "error" : "running"}>
                  {STATUS_LABELS[selectedJob.status]} · {selectedJob.progress_percent}%
                </span>
              </div>

              {/* 4步可视化进度条 */}
              <div className="wb-micro-steps" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))", marginBottom: 14 }}>
                {resolvePipelineSteps(selectedJob).map(s => (
                  <div key={s.label} className="wb-micro-step" data-state={s.state}>{s.label}</div>
                ))}
              </div>

              {selectedJob.status === "published" && selectedJob.published_pack_id && (
                <div className="wb-safety-bar" style={{ marginBottom: 14 }}>
                  <div className="wb-safety-summary">
                    <span style={{ color: "var(--status-success)", fontWeight: 600 }}>
                      ✓ 已双写保存至{selectedJob.visibility === "shared" ? "全团队共享知识库" : "我的个人知识库"}并热加载至创作中心
                    </span>
                    <div className="wb-chips">
                      <button type="button" className="wb-chip" disabled={loadingHandbook}
                        onClick={() => void handleOpenHandbook(selectedJob.published_pack_id!)}>
                        <BookOpen size={13} /> 查看架构手册
                      </button>
                      {onUseStylePack && (
                        <button type="button" className="wb-primary" style={{ minHeight: 30, padding: "4px 12px" }}
                          onClick={() => onUseStylePack(selectedJob.published_pack_id!)}>
                          立即用此风格写稿 →
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              )}

              {selectedJob.error && (
                <div className="wb-safety-bar" data-state="alert" style={{ margin: "12px 0" }}>
                  <div className="wb-safety-summary">
                    <span style={{ color: "var(--status-error)", fontWeight: 600 }}>错误：{selectedJob.error}</span>
                  </div>
                </div>
              )}

              {selectedJob.checkup && selectedJob.draft_pack && (
                <div style={{ display: "grid", gap: 16 }}>
                  {/* 1. 体检概览 */}
                  <div className="wb-disassembly-stats">
                    <div><span>有效精选 / 读取</span><strong>{selectedJob.checkup.sample_selected} / {selectedJob.checkup.sample_total} 条</strong></div>
                    <div><span>篇幅中位数</span><strong>{selectedJob.checkup.median_chars} 字</strong></div>
                    <div><span>平均句长</span><strong>{selectedJob.checkup.avg_sentence_chars} 字</strong></div>
                    <div><span>诊断原型</span><strong>{selectedJob.checkup.recommended_archetype_label}</strong></div>
                    <div><span>FunASR 转写</span><strong>{selectedJob.checkup.transcribed_count} 条（缓存 {selectedJob.checkup.asr_cache_hits}）</strong></div>
                  </div>

                  {/* 2. 已按点赞读取的高赞样本清单 */}
                  {selectedJob.checkup.selected_samples && selectedJob.checkup.selected_samples.length > 0 && (
                    <div className="wb-disassembly-box">
                      <h4>已按点赞读取并转写的高赞样本（前 {Math.min(8, selectedJob.checkup.selected_samples.length)} 条预览）</h4>
                      <div style={{ display: "grid", gap: 6, fontSize: 12.5 }}>
                        {selectedJob.checkup.selected_samples.slice(0, 8).map((s, idx) => (
                          <div key={s.note_id} style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
                            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                              {idx + 1}. {s.title}
                            </span>
                            <span style={{ color: "var(--text-muted)", flex: "none", fontFamily: "var(--font-mono)" }}>
                              ♥ {s.like_count.toLocaleString()} · {s.char_count} 字
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* 3. 核心结构全景：钩子 + 承接桥 + 口语词库 */}
                  <div className="wb-disassembly-two-col">
                    <div className="wb-disassembly-box">
                      <h4>前 3 秒开头钩子公式 & 承接桥</h4>
                      <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, lineHeight: 1.7 }}>
                        {(selectedJob.draft_pack.patterns.hooks || []).map(h => (
                          <li key={h.id}><strong>{h.name}</strong>：{h.template}</li>
                        ))}
                        {(selectedJob.draft_pack.patterns.bridges || []).map(b => (
                          <li key={b.id}><strong>[承接] {b.name}</strong>：{b.logic}</li>
                        ))}
                      </ul>
                    </div>

                    <div className="wb-disassembly-box">
                      <h4>分槽口语词库 & 书面转口语</h4>
                      <div style={{ display: "grid", gap: 8, fontSize: 12.5 }}>
                        {(selectedJob.draft_pack.oral_bank?.transition_slots || []).map(slot => (
                          <div key={slot.slot_id}>
                            <strong>{slot.name}：</strong>
                            <span style={{ color: "var(--text-secondary)" }}>{slot.phrases.join(" / ")}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>

                  {/* 4. 高危违规词剥离 & 过滤记录 */}
                  <div className="wb-disassembly-two-col">
                    <div className="wb-disassembly-box">
                      <h4>高危违规词剥离清单（{selectedJob.checkup.stripped_risk_findings.length}）</h4>
                      {selectedJob.checkup.stripped_risk_findings.length ? (
                        <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, color: "var(--status-error)" }}>
                          {selectedJob.checkup.stripped_risk_findings.map((f, i) => (
                            <li key={i}><strong>{f.pattern_label}</strong>：命中「{f.matched_text}」（{f.sample_title}）</li>
                          ))}
                        </ul>
                      ) : (
                        <p style={{ margin: 0, fontSize: 12.5, color: "var(--status-success)", display: "flex", alignItems: "center", gap: 6 }}>
                          <CheckCircle2 size={14} /> 未检出保录/导流等高危违规话术
                        </p>
                      )}
                    </div>

                    <div className="wb-disassembly-box">
                      <h4>样本过滤记录（{selectedJob.checkup.filtered_samples.length}）</h4>
                      {selectedJob.checkup.filtered_samples.length ? (
                        <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, color: "var(--text-secondary)" }}>
                          {selectedJob.checkup.filtered_samples.slice(0, 5).map((f, i) => (
                            <li key={i}><strong>{f.title}</strong>：{f.reason}</li>
                          ))}
                        </ul>
                      ) : (
                        <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-muted)" }}>全部样本均满足有效单人口播质量门槛。</p>
                      )}
                    </div>
                  </div>

                  {/* 5. 示范稿折叠预览 */}
                  {selectedJob.draft_pack.golden_anchors?.anchors && selectedJob.draft_pack.golden_anchors.anchors.length > 0 && (
                    <div className="wb-disassembly-box">
                      <button type="button" className="wb-rewrite" style={{ marginTop: 0, display: "inline-flex", alignItems: "center", gap: 6 }}
                        onClick={() => setShowAnchorsPreview(v => !v)}>
                        {showAnchorsPreview ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                        {showAnchorsPreview ? "收起单人口播示范稿预览" : `展开单人口播示范稿预览（${selectedJob.draft_pack.golden_anchors.anchors.length} 篇，0 串台）`}
                      </button>
                      {showAnchorsPreview && (
                        <div style={{ display: "grid", gap: 12, marginTop: 10 }}>
                          {selectedJob.draft_pack.golden_anchors.anchors.map(a => (
                            <div key={a.anchor_id} style={{ padding: 12, background: "var(--bg-card)", borderRadius: 8, border: "1px solid var(--border-hairline)" }}>
                              <strong style={{ display: "block", marginBottom: 6 }}>《{a.title}》</strong>
                              <p style={{ margin: 0, whiteSpace: "pre-wrap", fontSize: 12.5, lineHeight: 1.75, color: "var(--text-secondary)" }}>{a.body}</p>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  {/* 6. 用户确认与双写保存至知识库 */}
                  <div className="wb-disassembly-box">
                    <h4>确认结构并保存到「我的知识库」（双写：可读架构手册 + 可切换写稿风格）</h4>
                    <div className="wb-disassembly-form-grid">
                      <label className="wb-disassembly-field">
                        <span>风格包目录 ID（小写字母/数字/下划线）</span>
                        <input className="wb-field" value={editPackId} onChange={e => setEditPackId(e.target.value)} />
                      </label>
                      <label className="wb-disassembly-field">
                        <span>风格名称（展示于创作中心与知识库）</span>
                        <input className="wb-field" value={editDisplayName} onChange={e => setEditDisplayName(e.target.value)} />
                      </label>
                      <label className="wb-disassembly-field">
                        <span>去名化商业人格标签（对外不露真名）</span>
                        <input className="wb-field" value={editPublicLabel} onChange={e => setEditPublicLabel(e.target.value)} />
                      </label>
                      <label className="wb-disassembly-field">
                        <span>内容原型</span>
                        <select className="wb-field" value={editArchetype}
                          onChange={e => setEditArchetype(e.target.value as StylePackMeta["archetype"])}>
                          {ARCHETYPE_OPTIONS.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}
                        </select>
                      </label>
                    </div>

                    <div className="wb-disassembly-field" style={{ marginTop: 10 }}>
                      <span>一句话风格说明</span>
                      <input className="wb-field" value={editNotes} onChange={e => setEditNotes(e.target.value)} />
                    </div>

                    <div className="wb-disassembly-field" style={{ marginTop: 10 }}>
                      <span>防串台禁词表（写稿命中即一票否决，严禁出现原博主姓名或专属梗）</span>
                      <div className="wb-chips" style={{ marginBottom: 6 }}>
                        {editForbidden.map(term => (
                          <span key={term} className="wb-safety-tag" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                            {term}
                            <button type="button" aria-label={`移除禁词 ${term}`}
                              style={{ border: 0, background: "transparent", cursor: "pointer", padding: 0, color: "inherit" }}
                              onClick={() => setEditForbidden(prev => prev.filter(t => t !== term))}>
                              <X size={12} />
                            </button>
                          </span>
                        ))}
                      </div>
                      <div style={{ display: "flex", gap: 8 }}>
                        <input className="wb-field" placeholder="补充原博主专属梗或机构名，回车添加" value={newForbiddenInput}
                          onChange={e => setNewForbiddenInput(e.target.value)}
                          onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); addForbiddenTerm(); } }} />
                        <button type="button" className="wb-chip" onClick={addForbiddenTerm}><Plus size={13} /> 添加</button>
                      </div>
                    </div>

                    <div className="wb-disassembly-field" style={{ marginTop: 12 }}>
                      <span>主干叙事架构（至少勾选 3 套，已选 {editArchIds.length} 套）</span>
                      <div className="wb-style-pack-grid">
                        {selectedJob.draft_pack.patterns.architectures.map(arch => {
                          const checked = editArchIds.includes(arch.id);
                          return (
                            <button key={arch.id} type="button" className="wb-style-pack-option" aria-pressed={checked}
                              onClick={() => setEditArchIds(prev => prev.includes(arch.id) ? prev.filter(id => id !== arch.id) : [...prev, arch.id])}>
                              <div className="wb-style-pack-option-top">
                                <strong>{arch.name}</strong>
                                <span className="wb-arch-check" aria-hidden="true">{checked && <Check size={12} />}</span>
                              </div>
                              <p className="wb-style-pack-option-desc">{arch.preview_summary || arch.best_for}</p>
                              <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                                {arch.stages.join(" → ")}
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    {selectedJob.checkup.validation_warnings.length > 0 && (
                      <div style={{ marginTop: 10, fontSize: 12, color: "var(--status-waiting)", display: "flex", alignItems: "center", gap: 6 }}>
                        <AlertTriangle size={14} />
                        <span>提示：{selectedJob.checkup.validation_warnings.join("；")}</span>
                      </div>
                    )}

                    <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 10, marginTop: 16 }}>
                      <div className="wb-chips">
                        {isAdmin ? (
                          <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5 }}>
                            <input type="checkbox" checked={editVisibility === "shared"}
                              onChange={e => setEditVisibility(e.target.checked ? "shared" : "personal")} />
                            设为全团队共享（不勾选则仅自己可见）
                          </label>
                        ) : (
                          <span className="wb-arch-badge">保存范围：仅自己可见（个人知识库）</span>
                        )}
                        <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5, color: "var(--text-secondary)" }}>
                          <input type="checkbox" checked={overwriteExisting} onChange={e => setOverwriteExisting(e.target.checked)} />
                          允许覆盖同名 ID
                        </label>
                      </div>
                      <button type="button" className="wb-primary" disabled={publishing} onClick={() => void handlePublish()}>
                        {publishing ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <CheckCircle2 size={15} />}
                        {selectedJob.status === "published" ? "更新已保存的架构与风格" : "确认并保存到我的知识库 →"}
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {/* 我的知识库 · 已保存博主架构与风格包 */}
      <article className="wb-disassembly-card">
        <div className="wb-disassembly-card-head">
          <strong>我的博主架构知识库 & 可用风格（{stylePacks.length} 套 · 单人口播提词器）</strong>
        </div>
        <div className="wb-style-pack-grid">
          {stylePacks.map(pack => {
            const isPersonal = pack.visibility === "personal";
            const canDelete = !pack.is_default && (isAdmin || isPersonal);
            return (
              <div key={pack.pack_id} className="wb-style-pack-option" style={{ cursor: "default" }}>
                <div className="wb-style-pack-option-top">
                  <strong>{pack.display_name}</strong>
                  <span className="wb-arch-badge">{isPersonal ? "个人私有" : "团队共享"}</span>
                </div>
                <div className="wb-style-pack-option-meta">
                  <span>{pack.public_persona_label || pack.archetype_label}</span>
                  <span>·</span>
                  <span>{pack.length_policy.target_min_chars}–{pack.length_policy.target_max_chars} 字</span>
                  <span>·</span>
                  <span>{pack.architectures.length} 套架构</span>
                </div>
                {pack.notes && <p className="wb-style-pack-option-desc">{pack.notes}</p>}
                <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 6, marginTop: 6 }}>
                  <div className="wb-chips">
                    <button type="button" className="wb-rewrite" style={{ marginTop: 0 }} disabled={loadingHandbook}
                      onClick={() => void handleOpenHandbook(pack.pack_id)}>
                      查看架构手册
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
      </article>

      {/* 架构拆解手册预览弹窗 */}
      {handbookModal && (
        <dialog ref={handbookDialogRef} className="wb-dialog wb-drawer" aria-label={handbookModal.display_name}
          style={{ margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", width: "min(680px, 94vw)", borderRadius: 0 }}
          onCancel={() => setHandbookModal(null)}
          onClick={event => { if (event.target === event.currentTarget) setHandbookModal(null); }}>
          <header className="wb-recent-head">
            <span>{handbookModal.display_name} · 架构拆解手册</span>
            <div className="wb-chips">
              <button type="button" className="wb-chip" onClick={() => downloadHandbookMarkdown(handbookModal)}>
                <Download size={13} /> 导出 .md
              </button>
              <button type="button" className="wb-icon-btn" aria-label="关闭手册" onClick={() => setHandbookModal(null)}>×</button>
            </div>
          </header>
          <p style={{ fontSize: 12, color: "var(--text-muted)", margin: "0 0 12px" }}>
            知识库路径：{handbookModal.relative_path}（{handbookModal.visibility === "shared" ? "全团队共享" : "仅自己可见"} · structure_only 隔离）
          </p>
          <pre style={{
            whiteSpace: "pre-wrap", fontFamily: "var(--font-sans)", fontSize: 13.5, lineHeight: 1.75,
            background: "var(--bg-input)", padding: 16, borderRadius: 10, border: "1px solid var(--border-hairline)",
            overflowY: "auto", maxHeight: "calc(100dvh - 140px)", margin: 0,
          }}>
            {handbookModal.markdown}
          </pre>
        </dialog>
      )}
    </div>
  );
}
