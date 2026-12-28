"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle, Check, CheckCircle2, Cpu, FileJson, FileText, Loader2,
  Plus, RefreshCw, Sparkles, Trash2, Upload, Video, X,
} from "lucide-react";
import {
  deleteDisassemblyJob, deleteStylePack, fetchDisassemblyJobs, pollDisassemblyJob,
  publishDisassemblyJob, startDisassemblyFromMedia, startDisassemblyFromText,
  type ApiMode, type DisassemblyJobRecord, type StylePackMeta,
} from "@/lib/api-client";

interface DisassemblyStudioViewProps {
  stylePacks: StylePackMeta[];
  apiMode: ApiMode;
  onStylePacksChanged: () => void | Promise<void>;
  onNotify: (message: string) => void;
}

const ARCHETYPE_OPTIONS = [
  { id: "solo_deep_knowledge", label: "深度知识拆解（700–850字）" },
  { id: "short_sharp_pain", label: "短平快犀利避坑（250–450字）" },
  { id: "story_dialogue_reversal", label: "案例反转拆局（350–650字）" },
] as const;

const FORMAT_OPTIONS = [
  { id: "solo_teleprompter", label: "单人口播提词器（推荐）" },
  { id: "multi_role_script", label: "多角色对话台本" },
] as const;

const STATUS_LABELS: Record<DisassemblyJobRecord["status"], string> = {
  queued: "排队中",
  transcribing: "FunASR 转写中",
  diagnosing: "原型诊断中",
  extracting: "拆解骨架中",
  awaiting_confirmation: "待人工确认",
  published: "已上线",
  error: "执行失败",
};

export function DisassemblyStudioView({
  stylePacks,
  apiMode,
  onStylePacksChanged,
  onNotify,
}: DisassemblyStudioViewProps) {
  const [inputMode, setInputMode] = useState<"text" | "media">("text");
  const [creatorNickname, setCreatorNickname] = useState("");
  const [profileUrl, setProfileUrl] = useState("");
  const [preferredFormat, setPreferredFormat] = useState<"solo_teleprompter" | "multi_role_script">("solo_teleprompter");
  const [rawText, setRawText] = useState("");
  const [mediaFiles, setMediaFiles] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);

  const [jobs, setJobs] = useState<DisassemblyJobRecord[]>([]);
  const [asrQueue, setAsrQueue] = useState<{ max_workers: number; pending_tasks: number; cached_transcripts: number } | null>(null);
  const [socialDataXReady, setSocialDataXReady] = useState(false);
  const [loadingJobs, setLoadingJobs] = useState(true);
  const [selectedJobId, setSelectedJobId] = useState<string>("");

  // HITL confirmation editable state for selected job
  const [editPackId, setEditPackId] = useState("");
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editArchetype, setEditArchetype] = useState<StylePackMeta["archetype"]>("short_sharp_pain");
  const [editFormat, setEditFormat] = useState<"solo_teleprompter" | "multi_role_script">("solo_teleprompter");
  const [editNotes, setEditNotes] = useState("");
  const [editForbidden, setEditForbidden] = useState<string[]>([]);
  const [newForbiddenInput, setNewForbiddenInput] = useState("");
  const [editArchIds, setEditArchIds] = useState<string[]>([]);
  const [overwriteExisting, setOverwriteExisting] = useState(false);
  const [publishing, setPublishing] = useState(false);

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
  const hasRunningJob = jobs.some(j => ["queued", "transcribing", "diagnosing", "extracting"].includes(j.status));

  // Poll running jobs automatically
  useEffect(() => {
    if (!hasRunningJob) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const runningIds = jobs
          .filter(j => ["queued", "transcribing", "diagnosing", "extracting"].includes(j.status))
          .map(j => j.job_id);
        const updatedList = await Promise.all(runningIds.map(id => pollDisassemblyJob(id)));
        if (!active) return;
        const map = new Map(updatedList.map(j => [j.job_id, j]));
        setJobs(prev => prev.map(item => map.get(item.job_id) || item));
      } catch {
        // Retry on next cycle
      }
    }, 1400);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [hasRunningJob, jobs]);

  // Sync HITL editor fields whenever user switches selected job or its draft completes
  useEffect(() => {
    if (!selectedJob?.draft_pack) return;
    const m = selectedJob.draft_pack.manifest;
    setEditPackId(m.pack_id);
    setEditDisplayName(m.display_name);
    setEditArchetype(m.archetype);
    setEditFormat(m.format_type === "multi_role_script" ? "multi_role_script" : "solo_teleprompter");
    setEditNotes(m.notes || "");
    setEditForbidden(m.forbidden_identity_terms || []);
    setEditArchIds(selectedJob.draft_pack.patterns.architectures.map(a => a.id));
    setOverwriteExisting(false);
  }, [selectedJob?.job_id, selectedJob?.status]);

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
        // Plain text file is also fine
      }
      onNotify(`已导入文件：${file.name}`);
    } catch {
      onNotify("读取文件失败，请确认文件为 UTF-8 文本或 JSON");
    }
  }

  async function handleStartDisassembly() {
    if (submitting) return;
    if (!creatorNickname.trim()) {
      onNotify("请先填写对标博主昵称");
      return;
    }
    setSubmitting(true);
    try {
      let created: DisassemblyJobRecord;
      if (inputMode === "text") {
        if (rawText.trim().length < 20) {
          onNotify("请粘贴至少 1 篇口播逐字稿或标准采集包 JSON");
          return;
        }
        created = await startDisassemblyFromText({
          creator_nickname: creatorNickname.trim(),
          raw_text: rawText,
          profile_url: profileUrl.trim(),
          preferred_format_type: preferredFormat,
          mode: apiMode,
        });
      } else {
        if (!mediaFiles.length) {
          onNotify("请至少选择 1 个本地视频或音频文件");
          return;
        }
        created = await startDisassemblyFromMedia({
          creator_nickname: creatorNickname.trim(),
          profile_url: profileUrl.trim(),
          preferred_format_type: preferredFormat,
          mode: apiMode,
          files: mediaFiles,
        });
      }
      setJobs(prev => [created, ...prev.filter(j => j.job_id !== created.job_id)]);
      setSelectedJobId(created.job_id);
      setRawText("");
      setMediaFiles([]);
      onNotify(`已创建拆解任务：${created.creator_nickname}`);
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
      onNotify("至少需要勾选 3 套主干叙事架构");
      return;
    }
    setPublishing(true);
    try {
      const res = await publishDisassemblyJob(selectedJob.job_id, {
        pack_id: editPackId.trim().toLowerCase(),
        display_name: editDisplayName.trim(),
        archetype: editArchetype,
        format_type: editFormat,
        notes: editNotes.trim(),
        forbidden_identity_terms: editForbidden,
        selected_architecture_ids: editArchIds,
        overwrite: overwriteExisting,
      });
      setJobs(prev => prev.map(j => j.job_id === res.job.job_id ? res.job : j));
      await onStylePacksChanged();
      onNotify(`风格包「${res.style_pack.display_name}」已热加载上线，可立即在创作中心切换出稿！`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "上线风格包失败");
    } finally {
      setPublishing(false);
    }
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
      onNotify(err instanceof Error ? err.message : "删除拆解记录失败");
    }
  }

  async function handleDeleteLivePack(pack: StylePackMeta) {
    if (pack.is_default || pack.pack_id === "xiaolin") return;
    if (!window.confirm(`确定要从创作中心下线并删除风格包「${pack.display_name}」吗？`)) return;
    try {
      await deleteStylePack(pack.pack_id);
      await onStylePacksChanged();
      onNotify(`已下线风格包「${pack.display_name}」`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "下线风格包失败");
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
    <section className="wb-content wb-disassembly-page">
      <header className="wb-arch-toolbar">
        <div>
          <h1 style={{ margin: "0 0 6px" }}>博主拆解工坊（管理员灰度）</h1>
          <p>
            上传对标博主口播逐字稿、采集包 JSON 或本地音视频 → 本机 RTX 3080 FunASR 单队列转写 → 自动原型诊断与体检单确认 → 一键热加载上线至创作中心
          </p>
        </div>
        <div className="wb-chips">
          <span className="wb-arch-badge" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Cpu size={13} />
            FunASR 单队列：{asrQueue ? (asrQueue.pending_tasks ? `排队 ${asrQueue.pending_tasks} 项` : `空闲 · 已缓存 ${asrQueue.cached_transcripts} 条`) : "就绪"}
          </span>
          <span className="wb-arch-badge">
            SocialDataX 链接采集：{socialDataXReady ? "已配置" : "待接入 Key（阶段 3.2）"}
          </span>
          <button type="button" className="wb-chip" onClick={() => void syncJobs()}>
            <RefreshCw size={13} /> 刷新状态
          </button>
        </div>
      </header>

      {/* 新建拆解任务面板 */}
      <article className="wb-disassembly-card">
        <div className="wb-disassembly-card-head">
          <div className="wb-batch-tabs" role="tablist" aria-label="选择样本导入方式">
            <button type="button" role="tab" className="wb-batch-tab" aria-selected={inputMode === "text"}
              onClick={() => setInputMode("text")}>
              <FileText size={14} /> 粘贴逐字稿 / 采集包 JSON
            </button>
            <button type="button" role="tab" className="wb-batch-tab" aria-selected={inputMode === "media"}
              onClick={() => setInputMode("media")}>
              <Video size={14} /> 上传本地音视频（FunASR 转写）
            </button>
          </div>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            铁律：视频绝不用配文替代口播稿；新风格包必须经体检单确认才上线
          </span>
        </div>

        <div className="wb-disassembly-form-grid">
          <label className="wb-disassembly-field">
            <span>对标博主昵称 *</span>
            <input className="wb-field" placeholder="例如：板儿姐聊电车 / 许阿赛律师" value={creatorNickname}
              onChange={e => setCreatorNickname(e.target.value)} />
          </label>
          <label className="wb-disassembly-field">
            <span>小红书/抖音主页链接（选填，留档追溯）</span>
            <input className="wb-field" placeholder="https://www.xiaohongshu.com/user/profile/..." value={profileUrl}
              onChange={e => setProfileUrl(e.target.value)} />
          </label>
          <label className="wb-disassembly-field">
            <span>期望出稿形态</span>
            <select className="wb-field" value={preferredFormat}
              onChange={e => setPreferredFormat(e.target.value as "solo_teleprompter" | "multi_role_script")}>
              {FORMAT_OPTIONS.map(opt => <option key={opt.id} value={opt.id}>{opt.label}</option>)}
            </select>
          </label>
        </div>

        {inputMode === "text" ? (
          <div className="wb-disassembly-field" style={{ marginTop: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <span>口播逐字稿内容（多篇可用 <code>=== 标题 ===</code> 或 <code>---</code> 分隔，也可直接粘贴标准 <code>CreatorSampleBundle</code> JSON）</span>
              <label className="wb-chip" style={{ cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 6 }}>
                <FileJson size={13} /> 导入 JSON / TXT 文件
                <input type="file" accept=".json,.txt,.md" hidden
                  onChange={e => void handleJsonFileImport(e.target.files?.[0] || null)} />
              </label>
            </div>
            <textarea className="wb-field wb-disassembly-textarea" rows={7} value={rawText}
              placeholder={"=== 样本标题 1 ===\n这里粘贴第一篇真实口播逐字稿...\n\n=== 样本标题 2 ===\n这里粘贴第二篇真实口播逐字稿..."}
              onChange={e => setRawText(e.target.value)} />
          </div>
        ) : (
          <div className="wb-disassembly-field" style={{ marginTop: 12 }}>
            <span>选择本地视频或音频文件（支持 mp4 / mov / m4a / mp3 / wav，自动走 RTX 3080 FunASR 单队列转写并按内容哈希缓存）</span>
            <label className="wb-disassembly-dropzone">
              <Upload size={18} />
              <span>{mediaFiles.length ? `已选择 ${mediaFiles.length} 个音视频文件（点击重新选择）` : "点击选择 1–20 个对标博主口播视频/音频文件"}</span>
              <input type="file" multiple accept=".mp4,.mov,.mkv,.flv,.webm,.mp3,.m4a,.wav,.aac,.ogg" hidden
                onChange={e => setMediaFiles(Array.from(e.target.files || []))} />
            </label>
            {mediaFiles.length > 0 && (
              <div className="wb-chips">
                {mediaFiles.map(file => (
                  <span key={file.name + file.size} className="wb-arch-badge">
                    {file.name}（{(file.size / 1024 / 1024).toFixed(1)}MB）
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 14 }}>
          <button type="button" className="wb-primary" disabled={submitting} onClick={() => void handleStartDisassembly()}>
            {submitting ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <Sparkles size={15} />}
            {submitting ? "正在提交拆解任务…" : "开始一键拆解 →"}
          </button>
        </div>
      </article>

      {/* 任务队列 + 拆解体检单（HITL）双栏区 */}
      <div className="wb-disassembly-workspace">
        <aside className="wb-disassembly-card">
          <div className="wb-disassembly-card-head">
            <strong>拆解任务列表（{jobs.length}）</strong>
          </div>
          {loadingJobs ? (
            <p className="wb-empty">正在加载任务…</p>
          ) : !jobs.length ? (
            <p className="wb-empty">暂无拆解任务，在上方导入逐字稿或视频即可开始。</p>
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
                    <span>{new Date(job.created_at).toLocaleString("zh-CN")}</span>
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
              选择左侧拆解任务查看「拆解体检单」与 4 件套风格包草案。
            </div>
          ) : (
            <>
              <div className="wb-disassembly-card-head">
                <div>
                  <strong>{selectedJob.creator_nickname} · 拆解体检单与上线确认</strong>
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>{selectedJob.stage}</div>
                </div>
                <span className="wb-batch-stage-pill"
                  data-status={selectedJob.status === "published" ? "done" : selectedJob.status === "error" ? "error" : "running"}>
                  {STATUS_LABELS[selectedJob.status]} · {selectedJob.progress_percent}%
                </span>
              </div>

              {selectedJob.error && (
                <div className="wb-safety-bar" data-state="alert" style={{ margin: "12px 0" }}>
                  <div className="wb-safety-summary">
                    <span style={{ color: "var(--status-error)", fontWeight: 600 }}>错误：{selectedJob.error}</span>
                  </div>
                </div>
              )}

              {selectedJob.checkup && selectedJob.draft_pack && (
                <div style={{ display: "grid", gap: 16 }}>
                  {/* 诊断指标概览 */}
                  <div className="wb-disassembly-stats">
                    <div><span>有效精选 / 总样本</span><strong>{selectedJob.checkup.sample_selected} / {selectedJob.checkup.sample_total}</strong></div>
                    <div><span>篇幅中位数</span><strong>{selectedJob.checkup.median_chars} 字</strong></div>
                    <div><span>平均句长</span><strong>{selectedJob.checkup.avg_sentence_chars} 字</strong></div>
                    <div><span>诊断原型</span><strong>{selectedJob.checkup.recommended_archetype_label}</strong></div>
                    <div><span>FunASR 转写</span><strong>{selectedJob.checkup.transcribed_count} 条（缓存 {selectedJob.checkup.asr_cache_hits}）</strong></div>
                  </div>

                  {/* 诊断依据 */}
                  <div className="wb-disassembly-box">
                    <h4>第 0 步原型路由诊断</h4>
                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, lineHeight: 1.7 }}>
                      {selectedJob.checkup.diagnosis_reasons.map((r, i) => <li key={i}>{r}</li>)}
                    </ul>
                  </div>

                  {/* 过滤样本 & 违规词剥离清单 */}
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
                          <CheckCircle2 size={14} /> 样本中未检出保录/导流等高危违规话术
                        </p>
                      )}
                    </div>

                    <div className="wb-disassembly-box">
                      <h4>样本清洗过滤记录（{selectedJob.checkup.filtered_samples.length}）</h4>
                      {selectedJob.checkup.filtered_samples.length ? (
                        <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, color: "var(--text-secondary)" }}>
                          {selectedJob.checkup.filtered_samples.slice(0, 6).map((f, i) => (
                            <li key={i}><strong>{f.title}</strong>：{f.reason}</li>
                          ))}
                        </ul>
                      ) : (
                        <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-muted)" }}>全部样本均满足有效口播质量门槛。</p>
                      )}
                    </div>
                  </div>

                  {/* HITL 管理员可编辑配置 */}
                  <div className="wb-disassembly-box">
                    <h4>人工确认（HITL）与上线参数</h4>
                    <div className="wb-disassembly-form-grid">
                      <label className="wb-disassembly-field">
                        <span>风格包目录 ID（小写字母/数字/下划线）</span>
                        <input className="wb-field" value={editPackId} onChange={e => setEditPackId(e.target.value)} />
                      </label>
                      <label className="wb-disassembly-field">
                        <span>创作中心展示名</span>
                        <input className="wb-field" value={editDisplayName} onChange={e => setEditDisplayName(e.target.value)} />
                      </label>
                      <label className="wb-disassembly-field">
                        <span>内容原型</span>
                        <select className="wb-field" value={editArchetype}
                          onChange={e => setEditArchetype(e.target.value as StylePackMeta["archetype"])}>
                          {ARCHETYPE_OPTIONS.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}
                        </select>
                      </label>
                      <label className="wb-disassembly-field">
                        <span>呈现与 Word 导出形态</span>
                        <select className="wb-field" value={editFormat}
                          onChange={e => setEditFormat(e.target.value as "solo_teleprompter" | "multi_role_script")}>
                          {FORMAT_OPTIONS.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}
                        </select>
                      </label>
                    </div>

                    <div className="wb-disassembly-field" style={{ marginTop: 10 }}>
                      <span>风格一句话简介（展示于创作中心下拉卡片）</span>
                      <input className="wb-field" value={editNotes} onChange={e => setEditNotes(e.target.value)} />
                    </div>

                    <div className="wb-disassembly-field" style={{ marginTop: 10 }}>
                      <span>防串台禁词表（出稿红线命中即一票否决，严禁出现原博主姓名或专属梗）</span>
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
                      <span>提取出的主干叙事架构（至少保留 3 套，已选 {editArchIds.length} 套）</span>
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
                      <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5, color: "var(--text-secondary)" }}>
                        <input type="checkbox" checked={overwriteExisting} onChange={e => setOverwriteExisting(e.target.checked)} />
                        若同名 pack_id 已存在则允许覆盖更新
                      </label>
                      <button type="button" className="wb-primary" disabled={publishing} onClick={() => void handlePublish()}>
                        {publishing ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <CheckCircle2 size={15} />}
                        {selectedJob.status === "published" ? "重新确认并更新风格包" : "确认体检单并一键上线至创作中心 →"}
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {/* 已上线风格包总览 */}
      <article className="wb-disassembly-card" style={{ marginTop: 18 }}>
        <div className="wb-disassembly-card-head">
          <strong>当前已上线风格包（{stylePacks.length} 套 · 热加载实时生效）</strong>
        </div>
        <div className="wb-style-pack-grid">
          {stylePacks.map(pack => (
            <div key={pack.pack_id} className="wb-style-pack-option" style={{ cursor: "default" }}>
              <div className="wb-style-pack-option-top">
                <strong>{pack.display_name}</strong>
                <span className="wb-arch-badge">{pack.archetype_label}</span>
              </div>
              <div className="wb-style-pack-option-meta">
                <span>ID: {pack.pack_id}</span>
                <span>·</span>
                <span>{pack.length_policy.target_min_chars}–{pack.length_policy.target_max_chars} 字</span>
                <span>·</span>
                <span>{pack.format_label}</span>
                <span>·</span>
                <span>{pack.architectures.length} 套架构</span>
              </div>
              {pack.notes && <p className="wb-style-pack-option-desc">{pack.notes}</p>}
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 6 }}>
                <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                  防串台词 {pack.forbidden_identity_terms.length} 个
                </span>
                {pack.is_default ? (
                  <span className="wb-arch-badge">默认基准（受保护）</span>
                ) : (
                  <button type="button" className="wb-rewrite" style={{ marginTop: 0, color: "var(--status-error)" }}
                    onClick={() => void handleDeleteLivePack(pack)}>
                    下线删除
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </article>
    </section>
  );
}
