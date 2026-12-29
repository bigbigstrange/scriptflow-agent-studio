"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, FileClock, RefreshCw, X } from "lucide-react";
import { listJobs, pollGenerateBatch, fetchAdminMembers, type BatchJobResponse, type JobSummary } from "@/lib/api-client";
import "@/styles/workspace.css";

export function JobsView({ admin, onResume }: {
  admin: boolean; onResume: (job: BatchJobResponse) => void;
}) {
  const [team, setTeam] = useState(false);
  const [rows, setRows] = useState<JobSummary[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  const [cursor, setCursor] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [detail, setDetail] = useState<BatchJobResponse>();
  const preview = useRef<HTMLDialogElement>(null);
  const version = useRef(0);

  const refresh = useCallback(async (before = "") => {
    const token = ++version.current;
    setError("");
    setLoading(true);
    try {
      const page = await listJobs(team, before);
      if (token !== version.current) return;
      setRows(old => before ? [...old, ...page.jobs] : page.jobs);
      setCursor(page.before);
    } catch (err) {
      if (token === version.current) setError((err as Error).message);
    } finally {
      if (token === version.current) setLoading(false);
    }
  }, [team]);

  useEffect(() => {
    setRows([]);
    setCursor("");
    void refresh();
    if (team) void fetchAdminMembers().then(({ members }) => setNames(
      Object.fromEntries(members.map(m => [m.id, m.display_name + " · " + m.username]))
    )).catch(() => setNames({}));
    return () => { version.current++; };
  }, [refresh, team]);

  useEffect(() => {
    if (detail) preview.current?.showModal();
  }, [detail]);

  async function open(row: JobSummary) {
    const token = ++version.current;
    setError("");
    setLoading(true);
    try {
      const job = await pollGenerateBatch(row.job_id);
      if (token !== version.current) return;
      if (job.parameters && row.mine) onResume(job);
      else setDetail(job);
    } catch (err) {
      if (token === version.current) setError((err as Error).message);
    } finally {
      if (token === version.current) setLoading(false);
    }
  }

  return <section className="ws-page">
    <header><h1>生成任务</h1>
      <button type="button" aria-label="刷新任务" className="wb-icon-btn" disabled={loading} onClick={() => void refresh()}>
        <RefreshCw size={16} />
      </button>
    </header>
    {admin && <div className="ws-tabs">
      <button aria-pressed={!team} onClick={() => setTeam(false)}>我的任务</button>
      <button aria-pressed={team} onClick={() => setTeam(true)}>团队任务</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    <div className="ws-list" aria-busy={loading}>
      {!rows.length && <p className="wb-empty">{loading ? "正在读取任务…" : "暂无生成任务"}</p>}
      {rows.map(row => <button key={row.job_id} className="ws-row" disabled={loading} onClick={() => void open(row)}>
        <FileClock size={19} />
        <span className="ws-title"><strong>{row.topic}</strong>
          <small>{[team && (names[row.owner_id] || "已移除成员"), row.style_pack_name,
            row.submitted_at && new Date(row.submitted_at).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" })].filter(Boolean).join(" · ")}</small>
        </span>
        <span className="ws-tag" data-tone={row.done === row.total ? "ok" : "wait"}>
          {row.interrupted ? "已中断" : row.status === "running" ? "生成中" : row.done === row.total ? "已完成" : "有失败项"} {row.done}/{row.total}
        </span>
        <span className="ws-go">{row.mine ? "继续写稿" : "只读查看"} <ArrowRight size={14} /></span>
      </button>)}
    </div>
    {cursor && <button className="wb-chip" disabled={loading} onClick={() => void refresh(cursor)}>加载更多</button>}
    {detail && <dialog className="wb-dialog ws-dialog" ref={preview} onClose={() => setDetail(undefined)}>
      <header><h2>{detail.topic}</h2><button className="wb-icon-btn" aria-label="关闭" onClick={() => preview.current?.close()}><X size={16} /></button></header>
      <small>{detail.active_model} · 只读 · ¥{(detail.total_cost_cny ?? 0).toFixed(3)}</small>
      {detail.items.map(item => <article key={item.architecture_id}>
        <h3>{item.architecture_name}</h3>
        <strong>{item.script?.title}</strong>
        <p className="ws-text">{item.script?.body ?? item.error ?? item.stage}</p>
      </article>)}
    </dialog>}
  </section>;
}
