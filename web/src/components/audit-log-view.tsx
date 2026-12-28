"use client";

import { useEffect, useRef, useState } from "react";
import {
  copyTextToClipboard, fetchAuditLogDetail, fetchAuditLogs,
  type AuditAction, type AuditLogRecord, type AuditLogsResponse,
} from "@/lib/api-client";

const actions: Record<AuditAction, string> = {
  generate_script: "生成文稿", revise_script: "修改此稿", save_script: "保存文稿",
  delete_script: "删除文稿", export_docx: "导出 Word", upload_kb: "上传知识库",
  extract_rule: "规则抽象", sandbox_rerun: "沙盒试跑", publish_rule: "发布规则",
  rollback_rule: "回滚规则", save_personal_rule: "保存个人偏好",
  disassemble_creator: "拆解对标博主", publish_style_pack: "上线博主风格包",
};
const ranges = ["今日", "近 7 天", "本月", "全部"] as const;
function localDate(date: Date) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}
function datesFor(range: typeof ranges[number]) {
  if (range === "全部") return { date_from: "", date_to: "" };
  const start = new Date();
  const end = localDate(start);
  if (range === "本月") start.setDate(1);
  if (range === "近 7 天") start.setDate(start.getDate() - 6);
  return { date_from: localDate(start), date_to: end };
}
function cny(value: number) {
  return "¥" + value.toFixed(value > 0 && value < 0.01 ? 4 : 2) + " 元";
}

export function AuditLogView({ onNotify }: { onNotify?: (message: string) => void }) {
  const [dates, setDates] = useState(() => datesFor("全部"));
  const [operator, setOperator] = useState("");
  const [action, setAction] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [lastUpdatedAt, setLastUpdatedAt] = useState("");
  const [data, setData] = useState<AuditLogsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedRecord, setSelectedRecord] = useState<AuditLogRecord | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const dialogRef = useRef<HTMLDialogElement>(null);
  const selectedId = selectedRecord?.id;

  function openRecordDetail(record: AuditLogRecord) {
    setSelectedRecord(record);
    setDetailLoading(true);
    setDetailError("");
  }

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || !selectedId) return;
    let current = true;
    dialog.showModal();
    fetchAuditLogDetail(selectedId).then(detail => {
      if (current) setSelectedRecord(detail);
    }).catch((reason: unknown) => {
      if (current) setDetailError(reason instanceof Error ? reason.message : "操作详情加载失败");
    }).finally(() => {
      if (current) setDetailLoading(false);
    });
    return () => {
      current = false;
      dialog.close();
    };
  }, [selectedId]);

  async function copyFullText() {
    if (!selectedRecord?.script_body) return;
    const text = [selectedRecord.title, selectedRecord.script_body].filter(Boolean).join("\n\n");
    const copied = await copyTextToClipboard(text);
    onNotify?.(copied ? "已复制全文" : "浏览器未允许复制，请选中正文手动复制");
  }

  useEffect(() => {
    let current = true;
    let pending = false;
    async function loadLogs(silent: boolean) {
      if (pending) return;
      pending = true;
      if (!silent) setLoading(true);
      try {
        const result = await fetchAuditLogs({ ...dates, operator, action });
        if (!current) return;
        setData(result);
        setError("");
        setLastUpdatedAt(new Date().toLocaleTimeString("zh-CN", { hour12: false }));
      } catch (reason) {
        if (!current) return;
        const message = reason instanceof Error ? reason.message : "操作记录加载失败";
        setError(message.includes("（403）") ? "当前账号无权查看操作记录。" : message);
      } finally {
        pending = false;
        if (current && !silent) setLoading(false);
      }
    }
    function syncIfVisible() {
      if (document.visibilityState === "visible") void loadLogs(true);
    }
    void loadLogs(false);
    const timer = window.setInterval(syncIfVisible, 5000);
    document.addEventListener("visibilitychange", syncIfVisible);
    return () => {
      current = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", syncIfVisible);
    };
  }, [dates, operator, action, refresh]);

  return <section className="wb-history">
    <header className="wb-audit-head"><h1>操作记录与费用统计</h1>
      <div className="wb-chips">
        <span className="wb-audit-sub">每 5 秒自动同步{lastUpdatedAt && " · " + lastUpdatedAt}</span>
        <button className="wb-chip" disabled={loading} onClick={() => {
          setRefresh(value => value + 1);
          onNotify?.("正在刷新操作记录");
        }}>刷新</button>
      </div>
    </header>
    <div className="wb-audit-cards">
      {([["today", "今日总花费"], ["month", "本月总花费"], ["filtered", "当前筛选小计"]] as const).map(([key, label]) =>
        <div className="wb-audit-card" key={key}>
          <span>{label}</span>
          <div className="wb-audit-value">{data && !loading ? cny(data.summary[`${key}_cost_cny`]) : "—"}</div>
          {data && !loading && <div className="wb-audit-sub">约 ${data.summary[`${key}_cost_usd`].toFixed(4)} · {data.summary[`${key}_count`]} {key === "filtered" ? "条记录" : "次操作"}</div>}
        </div>)}
    </div>
    <div className="wb-chips">{ranges.map(range => {
      const preset = datesFor(range);
      const active = dates.date_from === preset.date_from && dates.date_to === preset.date_to;
      return <button key={range} className="wb-chip" aria-pressed={active} onClick={() => setDates(preset)}>{range}</button>;
    })}</div>
    <div className="wb-filter">
      <label>起始日期 <input type="date" value={dates.date_from} max={dates.date_to || undefined}
        onChange={event => setDates({ ...dates, date_from: event.target.value })} /></label>
      <label>结束日期 <input type="date" value={dates.date_to} min={dates.date_from || undefined}
        onChange={event => setDates({ ...dates, date_to: event.target.value })} /></label>
      <select aria-label="同事筛选" value={operator} onChange={event => setOperator(event.target.value)}>
        <option value="">全部成员</option>
        {(data?.operators || (operator ? [operator] : [])).map(name => <option key={name}>{name}</option>)}
      </select>
      <select aria-label="动作筛选" value={action} onChange={event => setAction(event.target.value)}>
        <option value="">全部动作</option>
        {Object.entries(actions).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
    </div>
    <div className="wb-table-wrap">
      <table className="wb-table" aria-label="操作记录">
        <thead><tr>{["时间", "同事 / 内网 IP", "动作", "选题 / 标题", "架构", "耗时", "本次花费"].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{!loading && data?.records.map(record => <tr key={record.id} className="wb-audit-row"
          onClick={() => openRecordDetail(record)}>
          <td><time dateTime={record.timestamp}>{new Date(record.timestamp).toLocaleString("zh-CN")}</time></td>
          <td>{record.operator_name || "未命名成员"}<div className="wb-audit-sub">{record.client_ip}</div></td>
          <td><span className="wb-audit-action-pill">{record.action_label}</span></td>
          <td><button type="button" className="wb-audit-title-btn" aria-haspopup="dialog">
            {record.title || record.topic || "查看详情"}
            {record.has_content && <span className="wb-audit-has-doc">查看稿件</span>}
          </button>{record.detail && <div className="wb-audit-sub" title={record.detail}>
            {record.detail.length > 48 ? record.detail.slice(0, 48) + "…" : record.detail}
          </div>}</td>
          <td>{record.architecture_name || record.architecture_id || "—"}</td>
          <td>{record.elapsed_seconds > 0 ? record.elapsed_seconds.toFixed(1) + "s" : "—"}</td>
          <td>{record.cost_cny > 0 || record.cost_usd > 0 ? <>{cny(record.cost_cny)}<div className="wb-audit-sub">约 ${record.cost_usd.toFixed(4)}</div></> : "—"}</td>
        </tr>)}</tbody>
      </table>
      {loading ? <div className="wb-empty" role="status">正在加载操作记录…</div>
        : error ? <div className="wb-empty" role="alert">{error}</div>
        : !data?.records.length && <div className="wb-empty" role="status">没有符合筛选条件的操作记录</div>}
    </div>
    {selectedRecord && <dialog ref={dialogRef} className="wb-dialog wb-drawer wb-audit-drawer"
      aria-label="操作记录详情" onCancel={() => setSelectedRecord(null)}
      onClick={event => {
        if (event.target !== event.currentTarget) return;
        const box = event.currentTarget.getBoundingClientRect();
        if (event.clientX < box.left || event.clientX > box.right ||
            event.clientY < box.top || event.clientY > box.bottom) setSelectedRecord(null);
      }}>
      <header>
        <div className="wb-audit-head">
          <span className="wb-audit-action-pill">{selectedRecord.action_label}</span>
          <button type="button" className="wb-icon-btn" aria-label="关闭操作详情"
            onClick={() => setSelectedRecord(null)}>×</button>
        </div>
        <time dateTime={selectedRecord.timestamp}>{new Date(selectedRecord.timestamp).toLocaleString("zh-CN")}</time>
        <div>{selectedRecord.operator_name || "未命名成员"} · {selectedRecord.client_ip}</div>
      </header>
      <div className="wb-audit-drawer-meta">
        <div>架构　{selectedRecord.architecture_name || selectedRecord.architecture_id || "—"}</div>
        <div>耗时　{selectedRecord.elapsed_seconds.toFixed(1)} 秒</div>
        <div>本次花费　{cny(selectedRecord.cost_cny)} / ${selectedRecord.cost_usd.toFixed(6)}</div>
        <div>Token　输入 {selectedRecord.input_tokens} / 输出 {selectedRecord.output_tokens} / 思考 {selectedRecord.thoughts_tokens}</div>
        <div>原选题　{selectedRecord.topic || "—"}</div>
      </div>
      <h2>{selectedRecord.title || "稿件正文"}</h2>
      <div className="wb-audit-drawer-body">
        {detailLoading ? <span role="status">正在加载正文…</span>
          : detailError ? <span role="alert">{detailError}</span>
          : selectedRecord.script_body?.trim() ? selectedRecord.script_body
          : "该条记录生成于文稿快照上线前，暂无留存正文（之后所有新生成/修改/保存的文稿均会自动留存全文）"}
      </div>
      <footer className="wb-audit-drawer-foot">
        <button type="button" className="wb-primary" onClick={copyFullText}
          disabled={detailLoading || !!detailError || !selectedRecord.script_body?.trim()}>复制全文</button>
        <button type="button" className="wb-chip" onClick={() => setSelectedRecord(null)}>关闭</button>
      </footer>
    </dialog>}
  </section>;
}
