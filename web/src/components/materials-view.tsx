"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, FileText, Plus, RefreshCw, Search, Users, X } from "lucide-react";
import {
  claimLegacy, fetchLegacy, previewLegacy, fetchStylePacks, type LegacyItem, type StylePackMeta,
  fetchAdminMembers, fetchIpProfiles, fetchMaterials, fetchReviewPolicy, grantIp, reviewMaterial, searchEvidence,
  submitMaterial, type Material, type MaterialDecision, type MemberAccount, type IPProfile,
} from "@/lib/api-client";
import "@/styles/workspace.css";

const labels = { pending: "待审批", approved: "已授权", rejected: "已退回", revoked: "已撤回" };
const memberName = (member: MemberAccount) => member.display_name + " · " + member.username;
const expired = (item: Material) => item.status === "approved" && item.expires &&
  new Date(item.expires + "T23:59:59.999+08:00").getTime() < Date.now();

export function Sheet({ title, onClose, children, busy }: {
  title: string; onClose: () => void; children: ReactNode; busy: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  return <dialog ref={dialog} className="wb-dialog ws-dialog" aria-label={title}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <header><h2>{title}</h2><button className="wb-icon-btn" aria-label="关闭" disabled={busy} onClick={onClose}><X size={17} /></button></header>
    {children}
  </dialog>;
}

function Choices({ title, options, ids, change }: {
  title: string; options: [string, string][]; ids: string[]; change: (ids: string[]) => void;
}) {
  return <fieldset className="ws-options"><legend>{title}</legend>
    {!options.length && <small>暂无可选项</small>}
    {options.map(([id, name]) => <label key={id}>
      <input type="checkbox" checked={ids.includes(id)}
        onChange={e => change(e.target.checked ? [...ids, id] : ids.filter(v => v !== id))} />{name}
    </label>)}
  </fieldset>;
}

type Panel = { type: "new" } | { type: "material"; item: Material } | { type: "grant"; ip: IPProfile };
type Directory = { members: MemberAccount[]; profiles: IPProfile[]; admin: boolean; accountId: string; allowSelf: boolean };

function Editor({ panel, directory, close, done }: {
  panel: Panel; directory: Directory; close: () => void; done: (message: string) => void;
}) {
  const { admin, members, profiles, accountId, allowSelf } = directory;
  const item = panel.type === "material" ? panel.item : undefined;
  const ip = panel.type === "grant" ? panel.ip : undefined;
  const [title, setTitle] = useState("");
  const [original, setOriginal] = useState("");
  const [snippet, setSnippet] = useState(item?.snippet ?? "");
  const [permission, setPermission] = useState(item?.permission ?? "");
  const [expires, setExpires] = useState(item?.expires ?? "");
  const [redacted, setRedacted] = useState(false);
  const [note, setNote] = useState("");
  const [ids, setIds] = useState((ip?.allowed_account_ids ?? item?.account_ids ?? []).filter(id =>
    members.some(m => m.id === id && m.enabled && m.id !== ip?.owner_key)));
  const [ips, setIps] = useState((item?.ip_ids ?? []).filter(id => profiles.some(p => p.profile_id === id)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const eligible = members.filter(m => m.enabled && m.id !== ip?.owner_key);
  const names = (values: string[]) => eligible.filter(m => values.includes(m.id)).map(memberName).join("、");
  const canApprove = admin && (allowSelf || item?.owner !== accountId);
  const ipNames = profiles.filter(p => ips.includes(p.profile_id)).map(p => p.name).join("、");
  const choices = <Choices title={ip ? "允许使用的成员" : "允许引用的成员"} ids={ids} change={setIds}
    options={eligible.map(m => [m.id, memberName(m)])} />;

  async function submit(action: MaterialDecision | "grant" | "new") {
    if (busy) return;
    setError("");
    setBusy(true);
    try {
      if (action === "new") {
        await submitMaterial(title.trim(), original.trim());
        done("资料已提交审批");
      } else if (ip && action === "grant") {
        if (!window.confirm("更新「" + ip.name + "」的使用权限？除创建者外，授权成员为" +
          (names(ids) || "无") + "。未选成员将失去使用权，旧任务和历史稿可能需要复核。")) return;
        await grantIp(ip, ids);
        done("IP 授权已更新");
      } else if (item && action !== "grant") {
        if (action === "approved" && !window.confirm("允许 " + names(ids) + " 用「" + ipNames +
          "」引用此脱敏片段并发送至写稿模型？原件不随授权分享。")) return;
        if (action === "revoked" && !window.confirm("撤回《" + item.title +
          "》的全部引用授权？新任务将停止引用，旧任务和稿件可能需要复核，已下载副本无法收回。")) return;
        await reviewMaterial(item.id, { version: item.version, status: action, note: note.trim(),
          ...(action === "approved" ? { snippet: snippet.trim(), redacted, permission: permission.trim(),
            expires: expires || null, account_ids: ids, ip_ids: ips } : {}) });
        done(labels[action]);
      }
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }

  return <Sheet title={ip?.name || (item && (item.title || "资料详情")) || "提交资料"} busy={busy} onClose={close}>
    {panel.type === "new" && <>
      <label className="ws-field">资料标题<input required value={title} maxLength={100} onChange={e => setTitle(e.target.value)} /></label>
      <label className="ws-field">原文<textarea required value={original} rows={8} maxLength={32000} onChange={e => setOriginal(e.target.value)} /></label>
      <small>原件仅你和本团队管理员可查看。通过审批后，指定成员和 IP 只能引用获准片段。</small>
      <button className="wb-primary" disabled={busy || !original.trim() || !title.trim()} onClick={() => void submit("new")}>提交审批</button>
    </>}
    {ip && <>
      {choices}
      <small>共享人设和写稿设置，不共享知识备注、个人规则或历史稿件。</small>
      <button className="wb-primary" disabled={busy} onClick={() => void submit("grant")}>更新 IP 授权</button>
    </>}
    {item && <>
      <small>{expired(item) ? "已过期" : labels[item.status]} · 第 {item.version} 版</small>
      <details open={item.status === "pending"}><summary>资料原文</summary><p className="ws-text ws-excerpt">{item.original}</p></details>
      {item.reviews?.length ? <details><summary>审批记录 · {item.reviews.length}</summary>
        {item.reviews.slice().reverse().map(row => <p key={row.version} className="ws-text">
          {labels[row.status]} · {members.find(m => m.id === row.reviewer)?.display_name || "管理员"}
          {row.self_review ? "（自审）" : ""} · {new Date(row.at).toLocaleString("zh-CN")}
          {row.note && " · " + row.note}
          {row.status === "approved" && <>
            <br />{row.permission} · {row.expires ? "有效至 " + row.expires : "未设截止日期"}
            <br />成员 · {row.account_ids?.map(id => members.find(m => m.id === id)?.display_name || id).join("、")}
            <br />IP · {row.ip_ids?.map(id => profiles.find(p => p.profile_id === id)?.name || id).join("、")}
            {row.snippet && <><br />批准片段 · {row.snippet}</>}
          </>}
        </p>)}</details> : null}
      {!canApprove && item.snippet && <p className="ws-text">{item.snippet}</p>}
      {canApprove && <>
        <label className="ws-field">可引用的脱敏片段<textarea rows={4} value={snippet} maxLength={450} onChange={e => setSnippet(e.target.value)} /></label>
        <label className="ws-field">使用许可依据<input value={permission} placeholder="许可范围、授权单编号等" maxLength={240} onChange={e => setPermission(e.target.value)} /></label>
        <label className="ws-field">许可截止日期（可选）<input type="date" value={expires} onChange={e => setExpires(e.target.value)} /></label>
        {choices}
        <Choices title="允许引用的 IP" ids={ips} change={setIps}
          options={profiles.map(p => [p.profile_id, p.name])} />
        <label className="ws-check"><input type="checkbox" checked={redacted} onChange={e => setRedacted(e.target.checked)} />已脱敏，已确认授权范围允许发送至写稿模型</label>
      </>}
      {admin && !canApprove && <small>本人提交的资料需由另一位管理员审批。</small>}
      {admin && <>
        <label className="ws-field">审批意见<input value={note} maxLength={400} placeholder="退回时必填" onChange={e => setNote(e.target.value)} /></label>
        <div className="ws-actions">
          {item.status === "pending" && <button className="wb-chip" disabled={busy || !note.trim()} onClick={() => void submit("rejected")}>退回</button>}
          {item.status === "approved" && <button className="wb-chip ws-danger" disabled={busy} onClick={() => void submit("revoked")}>撤回授权</button>}
          {canApprove && <button className="wb-primary" disabled={busy || !redacted || !snippet.trim() || !permission.trim() || !ips.length || !ids.length}
            onClick={() => void submit("approved")}>{item.status === "approved" ? "更新授权" : "批准引用"}</button>}
        </div>
      </>}
    </>}
    {error && <p role="alert">{error}</p>}
  </Sheet>;
}

function EvidenceSearch({ profiles }: { profiles: IPProfile[] }) {
  const usable = profiles.filter(p => p.can_use !== false);
  const [ip, setIp] = useState(usable[0]?.profile_id ?? "");
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Awaited<ReturnType<typeof searchEvidence>>>();
  const [error, setError] = useState("");
  const version = useRef(0);
  return <>
    <form className="ws-search" onSubmit={async e => {
      e.preventDefault();
      const token = ++version.current;
      setError(""); setHits(undefined);
      try {
        const rows = await searchEvidence(ip, query.trim());
        if (token === version.current) setHits(rows);
      } catch (err) { if (token === version.current) setError((err as Error).message); }
    }}>
      <select className="wb-field" aria-label="引用 IP" value={ip} onChange={e => { version.current++; setIp(e.target.value); setHits(undefined); }}>
        {usable.map(p => <option key={p.profile_id} value={p.profile_id}>{p.name}</option>)}
      </select>
      <input className="wb-field" type="search" aria-label="搜索授权片段" placeholder="搜索授权片段" value={query}
        onChange={e => { version.current++; setQuery(e.target.value); setHits(undefined); }} />
      <button className="wb-primary" disabled={!ip || !query.trim()}><Search size={15} />搜索</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {hits?.length === 0 && <p className="wb-empty">没有匹配的授权片段</p>}
    {hits?.map(hit => <p key={hit.relative_path} className="ws-excerpt ws-text">{hit.snippet}</p>)}
  </>;
}

function LegacyList({ entries, directory, done }: {
  entries: LegacyItem[]; directory: Directory; done: () => void;
}) {
  const [item, setItem] = useState<LegacyItem>();
  const [packs, setPacks] = useState<StylePackMeta[]>([]);
  const [payload, setPayload] = useState<Awaited<ReturnType<typeof previewLegacy>>["payload"]>();
  const [owner, setOwner] = useState("");
  const [ip, setIp] = useState("");
  const [pack, setPack] = useState("");
  const [source, setSource] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const names = { script: "旧稿", pack: "风格与手册", archive: "只读归档" };
  const member = directory.members.find(m => m.id === owner);
  const isScript = item?.kind === "script";
  const locked = !!item?.assignment;
  const profiles = directory.profiles.filter(p => p.is_builtin || p.owner_key === owner || p.allowed_account_ids?.includes(owner));
  const styles = packs.filter(p => p.visibility === "shared" || p.is_default || p.owner_key === owner);

  async function open(row: LegacyItem) {
    setItem(row); setPayload(undefined); setBusy(true); setError("");
    setOwner(row.assignment?.owner_id ?? ""); setSource(row.assignment?.source ?? "");
    setIp(row.assignment?.ip_id ?? ""); setPack(row.assignment?.pack_id ?? "");
    try {
      const [data, list] = await Promise.all([previewLegacy(row.id),
        row.kind === "script" ? fetchStylePacks() : { style_packs: [] }]);
      setPayload(data.payload);
      setPacks(list.style_packs);
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }

  async function claim() {
    if (!item || !member || busy || !window.confirm("将《" + item.title + "》归入 " + memberName(member) +
      " 的个人空间？本人及团队管理员可查看，确认后不能重新分配。")) return;
    setError(""); setBusy(true);
    try {
      await claimLegacy(item.id, { owner_id: owner, ip_id: ip, pack_id: pack, source: source.trim() });
      setItem(undefined); done();
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }

  return <div className="ws-list">
    {!entries.length && <p className="wb-empty">暂无旧数据</p>}
    {entries.map(row => <button key={row.id} className="ws-row" onClick={() => void open(row)}>
      <FileText size={18} /><span className="ws-title"><strong>{row.title}</strong>
        <small>{names[row.kind]} {directory.members.find(m => m.id === row.assignment?.owner_id)?.display_name}</small>
      </span><span className="ws-tag" data-tone={row.assignment?.done ? "ok" : "wait"}>
        {row.assignment?.done ? "已入库" : row.assignment ? "待继续" : "待认领"}</span>
      <span className="ws-go">{row.assignment?.done ? "查看" : "核对原件"} <ArrowRight size={14} /></span>
    </button>)}
    {item && <Sheet title={item.title} busy={busy} onClose={() => setItem(undefined)}>
      {!payload && busy && <small>正在加载原件…</small>}
      {payload && <>
        <small>{names[item.kind]}{payload.jobs && " · 关联 " + payload.jobs.length + " 条拆解记录"}
          {isScript && payload.stylePackName && " · 原风格「" + payload.stylePackName + "」"}
          {item.assignment && " · " + new Date(item.assignment.at).toLocaleString("zh-CN")}</small>
        {(isScript || payload.handbook) && <p className="ws-text ws-excerpt">
          {isScript ? payload.paragraphs?.map(p => p.text).join("\n\n") : payload.handbook}</p>}
        <details open={item.kind === "archive" && !payload.handbook}><summary>完整原件</summary>
          <p className="ws-excerpt ws-text">{JSON.stringify(payload, null, 2)}</p></details>
        {item.assignment?.done ? item.assignment.source && <p className="ws-text">许可依据 · {item.assignment.source}</p> : <>
          <label className="ws-field">归属成员<select value={owner} disabled={locked} onChange={e => {
            setOwner(e.target.value); setIp(""); setPack("");
          }}><option value="">选择成员</option>
            {directory.members.filter(m => m.enabled).map(m => <option key={m.id} value={m.id}>{memberName(m)}</option>)}
          </select></label>
          {isScript && <>
            <label className="ws-field">归属 IP<select value={ip} disabled={!owner || locked} onChange={e => setIp(e.target.value)}>
              <option value="">选择 IP</option>
              {profiles.map(p => <option key={p.profile_id} value={p.profile_id}>{p.name}</option>)}
            </select></label>
            <label className="ws-field">写稿风格<select value={pack} disabled={!owner || locked} onChange={e => setPack(e.target.value)}>
              <option value="">选择风格</option>
              {styles.map(p => <option key={p.pack_id} value={p.pack_id}>{p.display_name}</option>)}
            </select></label>
          </>}
          <label className="ws-field">归属与使用许可依据<input value={source} disabled={locked} maxLength={240} onChange={e => setSource(e.target.value)} /></label>
          {item.kind === "archive" && <small>仅归档，旧规则不会自动生效。</small>}
          <div className="ws-actions"><button className="wb-chip" disabled={busy} onClick={() => setItem(undefined)}>暂不处理</button>
            <button className="wb-primary" disabled={busy || !member || !source.trim() || (isScript && (!ip || !pack))}
              onClick={() => void claim()}>{locked ? "继续入库" : "确认归属并入库"}</button></div>
        </>}
      </>}
      {error && <p role="alert">{error}</p>}
    </Sheet>}
  </div>;
}

export function MaterialsView({ admin, accountId, onNotify, onChanged }: {
  admin: boolean; accountId: string; onNotify: (message: string) => void; onChanged: () => void;
}) {
  const [tab, setTab] = useState("资料");
  const [legacy, setLegacy] = useState<Awaited<ReturnType<typeof fetchLegacy>>>();
  const [items, setItems] = useState<Material[]>([]);
  const [directory, setDirectory] = useState<Directory>({ members: [], profiles: [], admin, accountId, allowSelf: false });
  const [panel, setPanel] = useState<Panel>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const serial = useRef(0);
  const refresh = useCallback(async () => {
    const token = ++serial.current;
    setLoading(true);
    setError("");
    try {
      const [materials, { profiles }, { members }, policy, inbox] = await Promise.all([
        fetchMaterials(), fetchIpProfiles(), admin ? fetchAdminMembers() : { members: [] }, fetchReviewPolicy(), fetchLegacy(),
      ]);
      if (token !== serial.current) return;
      setItems(materials.reverse());
      setLegacy(inbox);
      setDirectory({ members, profiles, admin, accountId, allowSelf: policy.allow_self });
    } catch (err) { if (token === serial.current) setError((err as Error).message); }
    finally { if (token === serial.current) setLoading(false); }
  }, [admin, accountId]);
  useEffect(() => { void refresh(); return () => { serial.current++; }; }, [refresh]);
  const custom = directory.profiles.filter(p => !p.is_builtin);
  const pending = items.filter(i => i.status === "pending");
  const visible = tab === "待审批" ? pending : items;
  const legacyTab = legacy?.manager ? "旧数据认领" : "已归档";
  const tabs = ["资料", ...(admin ? ["待审批", "IP 授权"] : []), "授权片段", ...(legacy?.manager || legacy?.entries.length ? [legacyTab] : [])];
  return <section className="ws-page">
    <header><h1>资料与审批</h1><div className="ws-actions">
      <button className="wb-icon-btn" aria-label="刷新资料" disabled={loading} onClick={() => void refresh()}><RefreshCw size={16} /></button>
      <button className="wb-primary" onClick={() => setPanel({ type: "new" })}><Plus size={15} />提交资料</button>
    </div></header>
    <div className="ws-tabs">{tabs.map(t => <button key={t} aria-pressed={t === tab} onClick={() => setTab(t)}>
      {t === "资料" ? admin ? "团队资料" : "我的资料" : t}{t === "待审批" && pending.length ? " " + pending.length : ""}
    </button>)}</div>
    {error && <p role="alert">{error}</p>}
    {loading ? <p className="wb-empty">正在加载…</p> : tab === legacyTab && legacy ?
      <LegacyList entries={legacy.entries} directory={directory} done={() => {
        onNotify("已确认归属并入库"); void refresh(); onChanged();
      }} /> : tab === "授权片段" ? <EvidenceSearch profiles={directory.profiles} /> :
      tab === "IP 授权" ? <div className="ws-list">
        {!custom.length && <p className="wb-empty">暂无自建 IP</p>}
        {custom.map(ip => <button className="ws-row" key={ip.profile_id} onClick={() => setPanel({ type: "grant", ip })}>
          <Users size={18} /><span className="ws-title"><strong>{ip.name}</strong>
            <small>{directory.members.find(m => m.id === ip.owner_key)?.display_name} · 已授权 {ip.allowed_account_ids?.length ?? 0} 人</small>
          </span><span className="ws-go">管理授权 <ArrowRight size={14} /></span>
        </button>)}
      </div> : <div className="ws-list">
        {!visible.length && <p className="wb-empty">{tab === "待审批" ? "暂无待审批资料" : "暂无资料"}</p>}
        {visible.map(item => <button key={item.id} className="ws-row" onClick={() => setPanel({ type: "material", item })}>
          <FileText size={18} /><span className="ws-title"><strong>{item.title || "未命名资料"}</strong>
            <small>{[directory.members.find(m => m.id === item.owner)?.display_name, "第 " + item.version + " 版",
              item.submitted_at && new Date(item.submitted_at).toLocaleDateString("zh-CN")].filter(Boolean).join(" · ")}</small></span>
          <span className="ws-tag" data-tone={expired(item) ? "" : item.status === "pending" ? "wait" : item.status === "approved" ? "ok" : ""}>
            {expired(item) ? "已过期" : labels[item.status]}</span>
          <span className="ws-go">{admin && item.status === "pending" ? "审批" : "查看"} <ArrowRight size={14} /></span>
        </button>)}
      </div>}
    {panel && <Editor panel={panel} directory={directory} close={() => setPanel(undefined)} done={message => {
      setPanel(undefined); onNotify(message); void refresh(); onChanged();
    }} />}
  </section>;
}
