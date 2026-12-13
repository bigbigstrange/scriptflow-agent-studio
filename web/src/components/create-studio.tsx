"use client";

import { useEffect, useRef, useState } from "react";
import { AudioLines, ChevronDown, FileText, ShieldCheck, Sparkles } from "lucide-react";
import {
  ARCHITECTURES, BRIDGE_TYPES, COUNTRIES_AND_SCHOOLS, HOOK_TYPES, PRESET_TOPICS,
  TARGET_AUDIENCES, type Architecture, type HistoryScript, type OfficialFinding,
  type Country, type OpeningOption, type PresetTopic, type ScriptParagraph,
} from "@/data/preview-data";
import { analyzeScriptRedlines, autoCleanAiStyle } from "@/lib/redline-checker";
import {
  checkRedlinesApi, exportDocxBlob, generateScript, mapBackendCriticToRedlineReport, prepareHooks,
  rewriteParagraph, triggerBlobDownload, type ApiMode, type BackendCriticReport,
  type PrepareHooksResponse, type StoredScriptRecordPayload,
} from "@/lib/api-client";
import "@/styles/workbench.css";

interface CreateStudioProps {
  loadedScript?: StoredScriptRecordPayload | null;
  countries?: Country[];
  apiConnected?: boolean;
  apiMode?: ApiMode;
  resetSignal?: number;
  recentScripts?: HistoryScript[];
  onOpenHistoryScript?: (script: HistoryScript) => void;
  onOpenPage?: (page: "knowledge" | "history" | "checker") => void;
  onStepChange?: (step: number) => void;
  onSaveToHistory?: (script: StoredScriptRecordPayload) => void | Promise<void>;
  onNotify?: (message: string) => void;
}

type Draft = Pick<StoredScriptRecordPayload, "title" | "paragraphs"> & Partial<StoredScriptRecordPayload> & { critic?: BackendCriticReport };
const steps = ["选题与人群", "官网核验与主干架构", "钩子与承接桥", "提词器编辑与质检"];
const sectionStyle = { display: "grid", gap: 16 };

export function ArchitectureDrawer({ architecture, onClose, onSelect }: {
  architecture: Architecture;
  onClose: () => void;
  onSelect?: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} className="wb-dialog wb-drawer" aria-label={architecture.exampleTitle}
    style={{ margin: "0 0 0 auto", height: "100dvh", maxHeight: "none", borderRadius: 0 }}
    onCancel={onClose} onClick={event => {
      if (event.target !== event.currentTarget) return;
      const box = event.currentTarget.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) onClose();
    }}>
    <header className="wb-recent-head"><span>{architecture.name}</span><button type="button" className="wb-icon-btn" aria-label="关闭示例文章" onClick={onClose}>×</button></header>
    <h2>{architecture.exampleTitle}</h2><p>{architecture.exampleMeta}</p>
    <h3>分段逻辑</h3><ol>{architecture.stages.map(stage => <li key={stage}>{stage}</li>)}</ol>
    <h3>示例文章</h3>{architecture.exampleParagraphs.map((p, i) => <p key={i}>{p}</p>)}
    {onSelect && <button className="wb-primary" onClick={onSelect}>选用此架构</button>}
  </dialog>;
}

function Findings({ items }: { items: OfficialFinding[] }) {
  return <div>{items.length === 0 && <p>此选题暂无预置核验依据。可在第一步选择院校，查看官网入口。</p>}
    {items.map(item => <article key={item.url} className="wb-check-item">
      <strong>{item.domain}</strong><p>{item.summary}</p>
      {item.conflictNote && <p><strong>以官网为准</strong> · {item.conflictNote}</p>}
      <a href={item.url} target="_blank" rel="noreferrer">{item.url}</a>
    </article>)}</div>;
}

function toggle(ids: string[], id: string) {
  return ids.includes(id) ? ids.filter(value => value !== id) : [...ids, id];
}

function Chips({ label, items, selected, onToggle }: {
  label: string; items: { id: string; name: string }[]; selected: string[]; onToggle: (id: string) => void;
}) {
  return <section><h3>{label}</h3><div className="wb-chips">{items.map(item =>
    <button key={item.id} className="wb-chip" aria-pressed={selected.includes(item.id)} onClick={() => onToggle(item.id)}>{item.name}</button>
  )}</div></section>;
}

function recommend(topic: string, audience: string[], preset?: PresetTopic) {
  if (/对比|比较|怎么选|择校/.test(topic)) return "multi_entity_comparison";
  if (/拒录|逆袭|个案|录取/.test(topic)) return "detective_flashback";
  if (/科研|资助|申博/.test(topic) || audience.includes("research")) return "evolution_blocks";
  if (preset) return preset.recommendedArchId;
  if (/费用|预算|回报|工签/.test(topic) || audience.some(id => ["budget", "jobs"].includes(id))) return "ideal_model_plus_friction";
  return "onion_four_layers";
}

function openings(topic: string, school: string, audience: string, preset: PresetTopic | undefined, hook: string, bridge: string): OpeningOption[] {
  const angle = ["申请条件", "时间安排", "材料要求"];
  return angle.map((point, i) => {
    const sample = preset?.openingOptions[i];
    const hookId = hook || sample?.hookId || ["interactive_quiz", "lived_pain", "conclusion_first"][i];
    const bridgeId = bridge || sample?.bridgeId || ["challenge_first_guess", "enter_sandbox", "promise_framework"][i];
    if (sample && hookId === sample.hookId && bridgeId === sample.bridgeId) return sample;
    const leads: Record<string, string> = {
      counterintuitive_data: "同一份申请，看1行要求和看全3项，答案可能完全不同。",
      escalating_anomalies: "名字相似、要求不同，连递交时间都可能错开。你会先查哪一项？",
      extreme_scene: "想象一下，鼠标已经移到提交键，屏幕上却还开着两版要求。",
      lived_pain: "材料准备到一半，才发现自己读的是旧页面，怎么办？",
      public_figure_reversal: "名校的招牌很亮，可落到你这份申请，究竟哪条规则算数？",
      interactive_quiz: "考你一下，看" + topic + "，你会先翻哪一页？",
      conclusion_first: "我的判断是，先弄清" + point + "，再决定要不要递交。",
    };
    const links: Record<string, string> = {
      one_sentence_diagnosis: "说白了，先把适用对象对上，再谈下一步。",
      challenge_first_guess: "你可能先想到排名。可排名回答不了谁有资格递交。",
      hidden_connection: "把课程页面和手里的日历摆在一起，两个日期就连起来了。",
      promise_framework: "拿张纸写三栏：适用对象、截止日期、还缺的材料。",
      source_work: "把项目页的申请要求翻出来，咱们逐条读。",
      enter_sandbox: "把申请想成过闸机，先看手里的票能走哪道门。",
    };
    return { id: String(i), hookId, bridgeId, text: leads[hookId] + "聊到“" + topic + "”，" +
      audience + "可以先看" + school + "的" + point + "。" + links[bridgeId] };
  });
}

function downloadDraft(draft: Draft, word: boolean) {
  // RTF unicode escapes use signed UTF-16 code units, including surrogate pairs.
  const rtfText = (value: string) => value.replace(/[\\{}]|[^\x20-\x7e]/g, char => {
    if (char === "\n") return "\\line ";
    if ("\\{}".includes(char)) return "\\" + char;
    const code = char.charCodeAt(0);
    return "\\u" + (code > 32767 ? code - 65536 : code) + "?";
  });
  const body = word
    ? "{\\rtf1\\ansi\\uc1\\fs44 " + [draft.title, ...draft.paragraphs.map(p => p.text)].map(rtfText).join("\\par\\par ") + "}"
    : "# " + draft.title + "\n\n" + draft.paragraphs.map(p => "## " + p.label + "\n\n" + p.text).join("\n\n");
  const url = URL.createObjectURL(new Blob([body], { type: word ? "application/rtf" : "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = (draft.title.trim() || "留学口播稿").replace(/[<>:"/\\|?*]/g, "_") + (word ? ".rtf" : ".md");
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function rewriteText(text: string, feedback: string) {
  const direct = feedback.match(/^改为[：:]\s*([\s\S]+)/);
  if (direct) return direct[1].trim();
  const sentences = autoCleanAiStyle(text).match(/[^。！？!?\n]+[。！？!?]?/g) || [];
  if (/精简|短|压缩/.test(feedback)) {
    if (sentences.length > 1) return sentences.slice(0, Math.ceil(sentences.length / 2)).join("");
    return autoCleanAiStyle(text).replace(/^[^，,]{2,12}[，,]/, "").replace(/，/g, "。");
  }
  if (/结论|前置/.test(feedback) && sentences.length > 1) return [sentences.at(-1), ...sentences.slice(0, -1)].join("");
  return (sentences.join("").replace(/[；;]/g, "。") || text) + "\n" + feedback;
}

export function CreateStudio(props: CreateStudioProps) {
  const { loadedScript, resetSignal } = props;
  const [session, setSession] = useState({ loadedScript, resetSignal, seed: loadedScript, serial: 0 });
  if (session.loadedScript !== loadedScript || session.resetSignal !== resetSignal) {
    const newLoad = loadedScript && (loadedScript.id !== session.loadedScript?.id || loadedScript !== session.loadedScript);
    setSession({ loadedScript, resetSignal, seed: newLoad ? loadedScript : null, serial: session.serial + 1 });
  }
  return <StudioSession key={session.serial} {...props} loadedScript={session.seed} />;
}

function StudioSession({
  loadedScript, onSaveToHistory, onNotify, recentScripts = [], onOpenHistoryScript, onOpenPage, onStepChange,
  countries: catalog = COUNTRIES_AND_SCHOOLS, apiConnected, apiMode = "auto",
}: CreateStudioProps) {
  const initial = PRESET_TOPICS.find(p => p.id === loadedScript?.id || p.title === loadedScript?.title);
  const [step, setStep] = useState(loadedScript ? 3 : 0);
  const [unlocked, setUnlocked] = useState(step);
  const [topic, setTopic] = useState(loadedScript?.topic || loadedScript?.title || "");
  const [countries, setCountries] = useState<string[]>(loadedScript?.countries ?? (loadedScript ? [loadedScript.country] : []));
  const [schoolIds, setSchools] = useState<string[]>(loadedScript?.schools ?? initial?.defaultSchools ?? []);
  const [audience, setAudience] = useState<string[]>(initial?.defaultAudienceIds || []);
  const [extra, setExtra] = useState(loadedScript?.audience || "");
  const [filter, setFilter] = useState<"country" | "school" | "audience" | null>(null);
  const [customAudienceOpen, setCustomAudienceOpen] = useState(false);
  const [architecture, setArchitecture] = useState(loadedScript?.architectureId || ARCHITECTURES[0].id);
  const [drawer, setDrawer] = useState<Architecture | null>(null);
  const [hook, setHook] = useState("");
  const [bridge, setBridge] = useState("");
  const [choice, setChoice] = useState(0);
  const [customOpening, setCustomOpening] = useState<string | null>(loadedScript?.paragraphs[0]?.text ?? null);
  const [locked, setLocked] = useState(loadedScript?.paragraphs[0]?.locked ?? true);
  const [versions, setVersions] = useState<Draft[]>(() => loadedScript?.versions?.length
    ? loadedScript.versions.map(v => ({ ...loadedScript, paragraphs: v.paragraphs })) : loadedScript ? [loadedScript] : []);
  const [version, setVersion] = useState(Math.max(0, versions.length - 1));
  const [prepared, setPrepared] = useState<PrepareHooksResponse | null>(null);
  const [busy, setBusy] = useState("");
  const [large, setLarge] = useState(false);
  const [tab, setTab] = useState(0);
  const [rewriteId, setRewriteId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState("");
  const topicInput = useRef<HTMLTextAreaElement>(null);
  const scriptId = useRef(loadedScript?.id);

  useEffect(() => {
    const main = document.querySelector(".wb-main");
    if (main) main.scrollTop = 0;
    else window.scrollTo({ top: 0 });
  }, [step]);

  useEffect(() => { onStepChange?.(step); }, [step, onStepChange]);

  const selectedCountries = catalog.filter(country => countries.includes(country.id));
  const countryLabel = selectedCountries.map(country => country.name).join("、");
  const availableSchools = selectedCountries.flatMap(country => country.schools);
  const preset = PRESET_TOPICS.find(p => p.title === topic.trim()) ?? (topic === loadedScript?.title ? initial : undefined);
  const selectedSchools = availableSchools.filter(s => schoolIds.includes(s.id));
  const readership = [extra.trim(), ...TARGET_AUDIENCES.filter(a => audience.includes(a.id)).map(a => a.name)].filter(Boolean).join("、") || "准备申请的同学";
  const rec = prepared?.recommended_arch_id ?? recommend(topic + " " + extra, audience, preset);
  const kbReferences = prepared?.kb_references ?? [];
  const findings = prepared?.official_findings ?? [...(preset?.officialFindings || []), ...selectedSchools.map(s => ({
    domain: s.official_domains[0], url: "https://" + s.official_domains[0] + "/", summary: s.name + "官网入口，申请要求待核对。", conflictNote: "",
  }))];
  const options = prepared?.hook_options.map(o => ({ id: o.option_id, hookId: o.hook_type_id, bridgeId: o.bridge_type_id, text: o.full_opening_text }))
    ?? openings(topic, selectedSchools[0]?.name || "目标院校", readership, preset, hook, bridge);
  const opening = customOpening ?? options[choice].text;
  const draft = versions[version];
  const body = draft?.paragraphs.map(p => p.text).join("\n\n") || "";
  const report = draft?.critic ? mapBackendCriticToRedlineReport(draft.critic, body) : analyzeScriptRedlines(body, draft?.title);
  const topicFields = { topic: topic.trim(), target_countries: countries, target_schools: schoolIds, target_audience: readership, mode: apiMode };
  const needsHooks = !prepared || architecture !== prepared.recommended_arch_id || (apiMode !== "auto" && prepared.mode_used !== apiMode);

  async function run(label: string, action: () => Promise<void>) {
    if (busy) return;
    setBusy(label);
    try { await action(); }
    catch (error) { onNotify?.(error instanceof Error ? error.message : "引擎请求失败，请重试。"); }
    finally { setBusy(""); }
  }

  function prepare(next: number, nextHook = "", nextBridge = "") {
    if (!apiConnected) {
      setPrepared(null);
      setArchitecture(recommend(topic + " " + extra, audience, preset));
      advance(next);
      return;
    }
    return run("核验中…", async () => {
      const data = await prepareHooks({ ...topicFields, preferred_architecture: next === 2 ? architecture : undefined,
        preferred_hook_id: nextHook || undefined, preferred_bridge_id: nextBridge || undefined });
      setPrepared(data); setArchitecture(data.recommended_arch_id);
      setHook(nextHook); setBridge(nextBridge); setChoice(0); setCustomOpening(null);
      setStep(next); setUnlocked(next);
    });
  }
  function selectPreferences(nextHook: string, nextBridge: string) {
    if (apiConnected) return prepare(2, nextHook, nextBridge);
    setHook(nextHook); setBridge(nextBridge); setChoice(0); setCustomOpening(null);
  }

  function advance(next: number) { setStep(next); setUnlocked(Math.max(unlocked, next)); }
  function selectPreset(p: PresetTopic) {
    setFilter(null); setCustomAudienceOpen(false);
    setTopic(p.title); setCountries(p.defaultCountries); setSchools(p.defaultSchools);
    setAudience(p.defaultAudienceIds); setExtra(""); setHook(""); setBridge(""); setChoice(0); setCustomOpening(null);
  }
  function snapshot(next: Draft) {
    setVersions([...versions, next]); setVersion(versions.length); setRewriteId(null);
  }
  function edit(next: Draft) { setVersions(versions.map((value, i) => i === version ? next : value)); }
  function generate() {
    if (apiConnected) {
      if (needsHooks || !prepared) return prepare(2, hook, bridge);
      return run("生成中…", async () => {
        const data = await generateScript({ ...topicFields, session_id: prepared.session_id, architecture_id: architecture,
          selected_hook_option_id: prepared.hook_options[choice].option_id, locked_opening_text: opening, lock_opening: locked });
        setVersions([{ title: data.title, paragraphs: data.paragraphs, architectureId: data.architecture_id,
          topic, countries, country: countryLabel, schools: schoolIds, audience: readership,
          modeUsed: data.mode_used, officialFindings: data.official_findings, critic: data.critic_report }]);
        setVersion(0); setRewriteId(null); advance(3);
      });
    }
    const arch = ARCHITECTURES.find(a => a.id === architecture)!;
    const paragraphs = preset ? preset.paragraphs.map(p => ({ ...p })) : [
      { id: "p1", label: "开头与承接桥", text: opening, locked },
      ...[
        "拿“" + topic + "”来说。" + readership + "先打开" + (selectedSchools[0]?.name || "目标院校") + "的项目页，圈出适用的入学年份。",
        "再看申请条件。把已有材料放左边，项目要求放右边，就像核对行李清单，一项项打钩。",
        "还有哪项对不上？把疑问连同项目名称记下来，递交前和招生办公室核实。",
      ].map((text, i) => ({ id: "p" + (i + 2), label: "", text, locked: false })),
    ];
    paragraphs[0] = { ...paragraphs[0], text: opening, locked };
    if (architecture !== preset?.recommendedArchId) {
      paragraphs.slice(1).forEach((p, i) => { p.label = arch.stages[Math.round(i * (arch.stages.length - 1) / Math.max(1, paragraphs.length - 2))]; });
    }
    snapshot({ title: topic.trim(), paragraphs }); advance(3);
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText([draft.title, ...draft.paragraphs.map(p => p.text)].join("\n\n"));
      onNotify?.("已复制纯文本");
    } catch { onNotify?.("浏览器未允许复制，可下载 Markdown"); }
  }
  function rewrite(p: ScriptParagraph) {
    if (p.locked) return;
    if (apiConnected) return run("重写中…", async () => {
      const data = await rewriteParagraph({ title: draft.title, paragraphs: draft.paragraphs,
        target_paragraph_id: p.id, instruction: feedback.trim(), mode: apiMode });
      const updated = data.paragraphs.find(item => item.id === p.id);
      if (!updated || data.rewritten_paragraph_id !== p.id) throw new Error("引擎返回的目标段落不匹配。");
      snapshot({ ...draft, paragraphs: draft.paragraphs.map(item => item.id === p.id ? { ...item, text: updated.text } : item),
        modeUsed: data.mode_used, critic: data.critic_report });
    });
    const text = rewriteText(p.text, feedback.trim());
    if (text === p.text) { onNotify?.("这段已是短句，可直接输入“改为：新句子”"); return; }
    snapshot({ ...draft, critic: undefined, paragraphs: draft.paragraphs.map(item => item.id === p.id ? { ...item, text } : item) });
  }
  function exportWord() {
    if (!apiConnected) return downloadDraft(draft, true);
    return run("导出中…", async () => {
      const blob = await exportDocxBlob({ title: draft.title, topic: draft.topic ?? topic, paragraphs: draft.paragraphs,
        architecture_id: draft.architectureId ?? architecture, official_findings: draft.officialFindings ?? findings });
      triggerBlobDownload(blob, (draft.title.trim() || "口播稿").replace(/[<>:"/\\|?*]/g, "_") + ".docx");
    });
  }
  function save() {
    scriptId.current ??= crypto.randomUUID();
    const record = { topic, countries, schools: schoolIds, audience: readership, officialFindings: findings,
      architectureId: architecture, country: countries[0] || "", ...draft, id: scriptId.current,
      criticScore: report.overallScore, criticPassed: report.passed, updatedAt: new Date().toISOString() };
    delete record.critic;
    return run("保存中…", async () => {
      await onSaveToHistory?.(record);
      if (!apiConnected) onNotify?.("已保存到历史文稿");
    });
  }

  return <section className={step === 0 ? "wb-creation-home" : "wb-content"} inert={Boolean(busy)} aria-busy={Boolean(busy)}>
    {step > 0 && <ol className="wb-stepper">{steps.map((name, i) => <li key={name}>
      <button className="wb-nav-btn" style={{ width: "auto", paddingInline: 4 }} disabled={i > unlocked} aria-current={step === i ? "step" : undefined} onClick={() => setStep(i)}>0{i + 1} {name}</button>
    </li>)}</ol>}
    {step === 0 && <>
      <header className="wb-home-hero">
        <div className="wb-home-kicker"><Sparkles size={15} />灵感，从这里开始</div>
        <h1>今天，想创作什么？</h1>
        <p>一个留学选题，一次官网实时核验，写出高完播口播稿。</p>
      </header>
      <div className="wb-format-switch" role="group" aria-label="创作方式">
        <button aria-pressed="true" onClick={() => topicInput.current?.focus()}><AudioLines size={18} />口播文稿创作</button>
        <button aria-pressed="false" disabled={!onOpenPage} onClick={() => onOpenPage?.("checker")}><ShieldCheck size={18} />已有稿件体检</button>
      </div>
      <div className="wb-fusion-intake">
        <textarea ref={topicInput} aria-label="口播选题" value={topic} rows={3}
          placeholder="输入留学选题、热点政策或学生痛点，例如：英国925镑留学生税对苏格兰大学的影响…"
          onChange={e => { setTopic(e.target.value); setCustomOpening(null); }} />
        <div className="wb-intake-controls">
          <button className="wb-chip" aria-label="选择国家或地区" aria-expanded={filter === "country"} onClick={() => setFilter(filter === "country" ? null : "country")}>
            <span>{countryLabel || "国家 / 地区"}</span><ChevronDown size={14} /></button>
          <button className="wb-chip" aria-label="选择目标院校" aria-expanded={filter === "school"} onClick={() => setFilter(filter === "school" ? null : "school")}>
            <span>{selectedSchools.map(s => s.name).join("、") || "目标院校"}</span><ChevronDown size={14} /></button>
          <button className="wb-chip" aria-label="选择目标受众" aria-expanded={filter === "audience"} onClick={() => setFilter(filter === "audience" ? null : "audience")}>
            <span>{audience.length || extra.trim() ? readership : "目标受众"}</span><ChevronDown size={14} /></button>
        </div>
        {filter && <div className="wb-intake-options">
          {(filter === "country" || (filter === "school" && !countries.length)) &&
            <Chips label="国家 / 地区" items={catalog} selected={countries} onToggle={id => {
              setCountries(toggle(countries, id));
              if (countries.includes(id)) setSchools(schoolIds.filter(s => !catalog.find(c => c.id === id)?.schools.some(item => item.id === s)));
            }} />}
          {filter === "school" && countries.length > 0 && <Chips label="目标院校" items={availableSchools} selected={schoolIds} onToggle={id => setSchools(toggle(schoolIds, id))} />}
          {filter === "audience" && <>
            <Chips label="目标受众" items={TARGET_AUDIENCES} selected={audience} onToggle={id => setAudience(toggle(audience, id))} />
            <button className="wb-rewrite" aria-expanded={customAudienceOpen} onClick={() => setCustomAudienceOpen(!customAudienceOpen)}>+ 自定义人群</button>
            {customAudienceOpen && <input autoFocus className="wb-field" aria-label="自定义人群" placeholder="输入自定义人群" value={extra} onChange={e => setExtra(e.target.value)} />}
          </>}
        </div>}
        <div className="wb-intake-actions">
          <small>{[countryLabel && "已选" + countryLabel, schoolIds.length > 0 && schoolIds.length + " 所院校", (audience.length > 0 || extra.trim()) && readership].filter(Boolean).join(" · ")}</small>
          <button className="wb-primary" disabled={!topic.trim() || Boolean(busy)} onClick={() => prepare(1)}>{busy || "核验官网并推荐架构 →"}</button>
        </div>
      </div>
      <div className="wb-home-links">
        {PRESET_TOPICS.slice(0, 3).map(p => <button key={p.id} onClick={() => selectPreset(p)}>{p.title}</button>)}
        <button disabled={!onOpenPage} onClick={() => onOpenPage?.("knowledge")}>留学知识库</button>
      </div>
      <section className="wb-home-recent">
        <header><h2>接着上次的灵感</h2><button disabled={!onOpenPage} onClick={() => onOpenPage?.("history")}>查看全部 →</button></header>
        {recentScripts.length ? <ul>{recentScripts.slice(0, 3).map(script => <li key={script.id}>
          <button disabled={!onOpenHistoryScript} onClick={() => onOpenHistoryScript?.(script)}><FileText size={16} />{script.title}</button>
        </li>)}</ul> : <p className="wb-empty">暂无历史文稿</p>}
      </section>
    </>}
    {step === 1 && <><h1>官网核验与主干架构</h1><details className="wb-panel" open>
      <summary className="wb-verification">官网实时核验条 · {prepared ? (prepared.mode_used === "live" ? "联网核验" : "演示模式") : "本地预览依据"}（{findings.length}）</summary><Findings items={findings} />
      {prepared?.conflicts_found.map((c, i) => <p key={i}>{c.field_name} · 本地 {JSON.stringify(c.local_value)} → 官网 {JSON.stringify(c.official_live_value)}</p>)}
      {prepared && <p>{prepared.routing_rationale}</p>}
      {kbReferences.length > 0 && <section>
        <h3>本地知识库事实参考</h3>
        <p>仅抽客观事实，与官网冲突时以官网为准。</p>
        <ul>{kbReferences.map(item => <li key={item.category_id + "/" + item.relative_path}>
          {item.name} · {item.category_name}
        </li>)}</ul>
      </section>}
      </details><div className="wb-architectures">{ARCHITECTURES.map(a => <article className="wb-architecture-card" key={a.id} style={{ borderColor: architecture === a.id ? "var(--accent)" : undefined }}>
        {a.id === rec && <small className="wb-verification">最匹配推荐</small>}<h3>{a.name}</h3><p>{a.bestFor}</p>
        <div className="wb-chips"><button className="wb-chip" aria-pressed={a.id === architecture} onClick={() => setArchitecture(a.id)}>{a.id === architecture ? "已选架构" : "选择架构"}</button>
        <button className="wb-rewrite" onClick={() => setDrawer(a)}>查看示例文章</button></div>
      </article>)}</div><div className="wb-chips"><button className="wb-chip" onClick={() => setStep(0)}>返回选题</button>
        <button className="wb-primary" onClick={() => apiConnected && needsHooks ? prepare(2, hook, bridge) : advance(2)}>{busy || "下一步 · 选择开头 →"}</button></div></>}
    {step === 2 && <><h1>钩子与承接桥</h1><div className="wb-panel">
      <button className="wb-chip" aria-pressed={!hook && !bridge} onClick={() => selectPreferences("", "")}>AI 自动搭配</button>
      <Chips label="钩子" items={HOOK_TYPES} selected={[options[choice].hookId]} onToggle={id => selectPreferences(id, bridge)} />
      <p>小Lin说原片 · {HOOK_TYPES.find(h => h.id === options[choice].hookId)?.xiaolinExample}</p>
      <Chips label="承接桥" items={BRIDGE_TYPES} selected={[options[choice].bridgeId]} onToggle={id => selectPreferences(hook, id)} />
      <p>小Lin说原片 · {BRIDGE_TYPES.find(b => b.id === options[choice].bridgeId)?.xiaolinExample}</p>
      </div><div className="wb-openings">{options.map((o, i) => <button className="wb-opening-card" key={o.id} aria-pressed={choice === i} onClick={() => { setChoice(i); setCustomOpening(null); }}>
        <strong>方案 {"ABC"[i]}</strong><p>{HOOK_TYPES.find(h => h.id === o.hookId)?.name} · {BRIDGE_TYPES.find(b => b.id === o.bridgeId)?.name}</p>
        <p>{o.text}</p><small>{Array.from(o.text).length} 字 · 前3句{analyzeScriptRedlines(o.text).items.find(item => item.id === "conclusion")?.status === "pass" ? "已亮结论" : "待亮结论"}</small>
      </button>)}</div><div className="wb-panel" style={sectionStyle}><label>微调方案 {"ABC"[choice]} 的开头<textarea className="wb-field" rows={4} value={opening} onChange={e => setCustomOpening(e.target.value)} /></label>
        <label><input type="checkbox" role="switch" checked={locked} onChange={e => setLocked(e.target.checked)} /> 锁定开头，后续重写不改动</label>
        <div className="wb-chips"><button className="wb-chip" onClick={() => setStep(1)}>返回架构</button><button className="wb-primary" disabled={!opening.trim() || !topic.trim() || Boolean(busy)} onClick={generate}>{busy || (apiConnected && needsHooks ? "刷新候选开头" : "生成完整口播稿 →")}</button></div>
      </div></>}
    {step === 3 && draft && <><h1>提词器编辑与质检</h1>
      <div className="wb-versions" style={{ marginBottom: 16 }}>{versions.map((_, i) => <button key={i} aria-pressed={version === i} onClick={() => { setVersion(i); setRewriteId(null); }}>V{i + 1}</button>)}
        <button aria-pressed={large} onClick={() => setLarge(!large)}>提词器大字号</button><button onClick={copy}>复制纯文本</button>
        <button onClick={exportWord}>{apiConnected ? "导出 Word" : "导出 Word 提词器预览"}</button><button onClick={() => downloadDraft(draft, false)}>导出 Markdown</button>
        <button onClick={save} disabled={!onSaveToHistory || !draft.title.trim()}>保存到历史文稿</button>
      </div><div className="wb-editor"><div className="wb-panel">
        <input className="wb-field" aria-label="文稿标题" value={draft.title} style={{ fontSize: large ? 28 : 20, fontWeight: 650 }} onChange={e => edit({ ...draft, critic: undefined, title: e.target.value })} />
        {draft.paragraphs.map(p => <section className="wb-paragraph" key={p.id}>
          <strong className={p.locked ? "wb-locked-opening" : undefined}>{p.locked && "[已锁定开头] "}{p.label}</strong>
          <textarea aria-label={p.label} rows={Math.max(3, Math.ceil(p.text.length / (large ? 20 : 34)))} style={{ fontSize: large ? 26 : 16 }} readOnly={p.locked} value={p.text}
            onChange={e => edit({ ...draft, critic: undefined, paragraphs: draft.paragraphs.map(item => item.id === p.id ? { ...p, text: e.target.value } : item) })} />
          {!p.locked && <button className="wb-rewrite" aria-expanded={rewriteId === p.id} onClick={() => { setRewriteId(rewriteId === p.id ? null : p.id); setFeedback(""); }}>只改这一段</button>}
          {rewriteId === p.id && !p.locked && <div style={sectionStyle}><label>修改意见<textarea rows={2} placeholder="精简、结论前置、改为：…，或输入要补充的口播原句" value={feedback} onChange={e => setFeedback(e.target.value)} /></label>
            <button className="wb-primary" disabled={!feedback.trim() || Boolean(busy)} onClick={() => rewrite(p)}>{busy || "提交单段重写"}</button></div>}
        </section>)}</div><aside className="wb-panel wb-inspector"><div className="wb-tabs" role="tablist" aria-label="检查面板">
          {["实时红线质检", "官网核验依据"].map((name, i) => <button role="tab" aria-selected={i === tab} key={name} onClick={() => setTab(i)}>{name}</button>)}</div>
          {tab === 0 ? <div role="tabpanel"><h2>{report.overallScore} / 100</h2><p>{report.stats.charCount} 字 · 长句 {report.stats.longSentenceCount} 句（{Math.round(report.stats.longSentenceRatio * 100)}%）</p>
            {draft.critic && <p>后端权威复核 · {report.vetoCount} 项否决</p>}
            {apiConnected && <button className="wb-chip" disabled={!body.trim()} onClick={() => run("复核中…", async () => {
              edit({ ...draft, critic: await checkRedlinesApi(draft.title, body) });
            })}>{busy || "调用后端权威复核"}</button>}
            {report.items.map(item => <div key={item.id} className="wb-check-item" data-status={item.status}><strong>{{ pass: "✓ 通过", warn: "△ 提醒", veto: "× 否决" }[item.status]} · {item.name}</strong><div>{item.detail}</div></div>)}
            <button className="wb-rewrite" onClick={() => {
              const title = autoCleanAiStyle(draft.title);
              const paragraphs: ScriptParagraph[] = draft.paragraphs.map(p => p.locked ? p : { ...p, text: autoCleanAiStyle(p.text) });
              if (title !== draft.title || paragraphs.some((p, i) => p.text !== draft.paragraphs[i].text)) snapshot({ ...draft, title, paragraphs, critic: undefined });
              else onNotify?.("可编辑内容中没有待清理的 AI 书面词");
            }}>一键清理 AI 书面词</button></div> : <div role="tabpanel"><p>{draft.officialFindings ? "官网核验依据" : "本地预览核验依据"}</p><Findings items={draft.officialFindings ?? findings} /></div>}
        </aside></div></>}
    {drawer && <ArchitectureDrawer architecture={drawer} onClose={() => setDrawer(null)} onSelect={() => { setArchitecture(drawer.id); setDrawer(null); }} />}
  </section>;
}
