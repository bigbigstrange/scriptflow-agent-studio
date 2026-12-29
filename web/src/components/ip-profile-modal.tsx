"use client";

import { useEffect, useRef, useState } from "react";
import { Loader2, Trash2, X } from "lucide-react";
import {
  createIpProfile, deleteIpProfile, updateIpProfile,
  type IndustryPreset, type IPProfile, type TrafficMode,
} from "@/lib/api-client";

interface IPProfileModalProps {
  open: boolean;
  editing: IPProfile | null;
  industries: IndustryPreset[];
  onClose: () => void;
  onSaved: (profile: IPProfile) => void;
  onDeleted?: (profileId: string) => void;
  onNotify: (msg: string) => void;
}

export function IPProfileModal({
  open,
  editing,
  industries,
  onClose,
  onSaved,
  onDeleted,
  onNotify,
}: IPProfileModalProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [industry, setIndustry] = useState("general");
  const [personaName, setPersonaName] = useState("");
  const [personaBio, setPersonaBio] = useState("");
  const [targetAudience, setTargetAudience] = useState("");
  const [businessScope, setBusinessScope] = useState("");
  const [toneNotes, setToneNotes] = useState("");
  const [forbiddenText, setForbiddenText] = useState("");
  const [knowledgeNotes, setKnowledgeNotes] = useState("");
  const [defaultTrafficMode, setDefaultTrafficMode] = useState<TrafficMode>("pure_organic");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (editing) {
      setName(editing.name);
      setIndustry(editing.industry || "general");
      setPersonaName(editing.persona_name || "");
      setPersonaBio(editing.persona_bio || "");
      setTargetAudience(editing.target_audience || "");
      setBusinessScope(editing.business_scope || "");
      setToneNotes(editing.tone_notes || "");
      setForbiddenText((editing.forbidden_terms || []).join("、"));
      setKnowledgeNotes(editing.knowledge_notes || "");
      setDefaultTrafficMode(editing.default_traffic_mode || "pure_organic");
    } else {
      setName("");
      setIndustry("general");
      setPersonaName("");
      setPersonaBio("");
      setTargetAudience("");
      setBusinessScope("");
      setToneNotes("");
      setForbiddenText("");
      setKnowledgeNotes("");
      setDefaultTrafficMode("pure_organic");
    }
  }, [open, editing]);

  if (!open) return null;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      onNotify("请填写 IP 名称");
      return;
    }
    setSaving(true);
    const forbiddenTerms = forbiddenText
      .split(/[、,，\n]+/)
      .map(s => s.trim())
      .filter(Boolean);
    const payload = {
      name: name.trim(),
      industry,
      persona_name: personaName.trim(),
      persona_bio: personaBio.trim(),
      target_audience: targetAudience.trim(),
      business_scope: businessScope.trim(),
      tone_notes: toneNotes.trim(),
      forbidden_terms: forbiddenTerms,
      knowledge_notes: knowledgeNotes.trim(),
      default_traffic_mode: defaultTrafficMode,
    };
    try {
      const res = editing
        ? await updateIpProfile(editing.profile_id, payload)
        : await createIpProfile(payload);
      onSaved(res.profile);
      onNotify(editing ? `已更新「${res.profile.name}」` : `已创建「${res.profile.name}」`);
      onClose();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!editing || editing.is_builtin) return;
    if (!window.confirm(`确定删除「${editing.name}」？档案删除后无法恢复，关联旧稿仍会保留。`)) return;
    setSaving(true);
    try {
      await deleteIpProfile(editing.profile_id);
      onDeleted?.(editing.profile_id);
      onNotify(`已删除「${editing.name}」`);
      onClose();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "删除失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog
      ref={ref}
      className="wb-dialog studio-profile"
      aria-label={editing ? "编辑我的 IP 档案" : "新建我的 IP 档案"}
      style={{ width: "min(560px, calc(100vw - 32px))", maxHeight: "90dvh", overflowY: "auto" }}
      onCancel={e => { e.preventDefault(); onClose(); }}
      onClick={e => {
        const rect = e.currentTarget.getBoundingClientRect();
        if (e.target === e.currentTarget && !saving &&
          (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom)) onClose();
      }}
    >
      <header className="wb-recent-head" style={{ marginBottom: 14 }}>
        <strong style={{ fontSize: 16 }}>{editing ? "编辑我的 IP 档案" : "新建我的 IP 档案"}</strong>
        <button type="button" className="wb-icon-btn" aria-label="关闭" onClick={onClose}>
          <X size={16} />
        </button>
      </header>

      <form onSubmit={e => void handleSubmit(e)} style={{ display: "grid", gap: 12 }}>
        <div className="wb-disassembly-form-grid">
          <label className="wb-disassembly-field">
            <span>IP 名称 *</span>
            <input
              className="wb-field"
              required autoFocus placeholder="例如：张工聊电车"
              value={name}
              onChange={e => setName(e.target.value)}
            />
          </label>
          <label className="wb-disassembly-field">
            <span>所属领域 *</span>
            <select className="wb-field" value={industry} onChange={e => setIndustry(e.target.value)}>
              {industries.map(item => (
                <option key={item.id} value={item.id}>{item.label}</option>
              ))}
            </select>
          </label>
        </div>

        <div className="wb-disassembly-form-grid">
          <label className="wb-disassembly-field">
            <span>出镜称谓</span>
            <input
              className="wb-field"
              placeholder="不填则不绑定固定人设"
              value={personaName}
              onChange={e => setPersonaName(e.target.value)}
            />
          </label>
          <label className="wb-disassembly-field">
            <span>目标受众</span>
            <input
              className="wb-field"
              placeholder="例如：预算15-30万准备买车的家庭"
              value={targetAudience}
              onChange={e => setTargetAudience(e.target.value)}
            />
          </label>
        </div>

        <label className="wb-disassembly-field">
          <span>一句话身份定位</span>
          <input
            className="wb-field"
            placeholder="例如：10年新能源三电研发工程师，专讲电车真实参数与避坑"
            value={personaBio}
            onChange={e => setPersonaBio(e.target.value)}
          />
        </label>

        <details open={editing ? true : undefined}>
          <summary>更多设置</summary>
          <div className="studio-profile-extra">
          <label className="wb-disassembly-field">
            <span>业务资料与案例</span>
          <textarea
            className="wb-field"
            rows={4}
            placeholder="仅填写可用于写稿的脱敏信息"
            value={knowledgeNotes}
            onChange={e => setKnowledgeNotes(e.target.value)}
          />
        </label>

        <div className="wb-disassembly-form-grid">
          <label className="wb-disassembly-field">
            <span>个人避讳词</span>
            <input
              className="wb-field"
              placeholder="例如：竞品名称、绝对化承诺词"
              value={forbiddenText}
              onChange={e => setForbiddenText(e.target.value)}
            />
          </label>
          <label className="wb-disassembly-field">
            <span>默认结尾模式</span>
            <select
              className="wb-field"
              value={defaultTrafficMode}
              onChange={e => setDefaultTrafficMode(e.target.value as TrafficMode)}
            >
              <option value="pure_organic">纯自然流（无钩子）</option>
              <option value="organic_soft_hook">自然流（轻互动钩子）</option>
            </select>
          </label>
        </div>

          <label className="wb-disassembly-field"><span>语气偏好</span>
            <input className="wb-field" value={toneNotes} onChange={e => setToneNotes(e.target.value)} />
          </label>
          <label className="wb-disassembly-field"><span>业务范围</span>
            <input className="wb-field" value={businessScope} onChange={e => setBusinessScope(e.target.value)} />
          </label>
          </div>
        </details>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginTop: 6 }}>
          {editing && !editing.is_builtin ? (
            <button type="button" className="wb-chip" style={{ color: "var(--status-error)" }} disabled={saving} onClick={() => void handleDelete()}>
              <Trash2 size={13} /> 删除
            </button>
          ) : <span />}
          <div className="wb-chips">
            <button type="button" className="wb-chip" onClick={onClose}>取消</button>
            <button type="submit" className="wb-primary" disabled={saving}>
              {saving && <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} />}
              {editing ? "保存修改" : "创建并使用"}
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
