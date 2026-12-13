"use client";

import { useState } from "react";
import { ARCHITECTURES, SAMPLE_BAD_DRAFT } from "@/data/preview-data";
import { analyzeScriptRedlines, autoCleanAiStyle } from "@/lib/redline-checker";
import { checkRedlinesApi, mapBackendCriticToRedlineReport, type BackendCriticReport } from "@/lib/api-client";

const v1 = ARCHITECTURES.find(item => item.id === "onion_four_layers")!;
const statusLabels = { pass: "通过", warn: "待优化", veto: "否决" };

export function RedlineCheckerView({ onNotify, apiConnected }: { onNotify: (message: string) => void; apiConnected?: boolean }) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [checking, setChecking] = useState(false);
  const [checked, setChecked] = useState<{ title: string; body: string; report: BackendCriticReport } | null>(null);
  const authoritative = apiConnected && checked?.title === title && checked.body === body ? checked.report : null;
  const report = authoritative ? mapBackendCriticToRedlineReport(authoritative, body) : analyzeScriptRedlines(body, title);
  const { charCount, estimatedSeconds, longSentenceRatio } = report.stats;
  const hasText = Boolean(title.trim() || body.trim());
  const result = report.vetoCount ? "否决" : report.passed ? "质检通过" : hasText ? "待优化" : "待输入";

  function fill(nextTitle: string, nextBody: string) {
    setTitle(nextTitle);
    setBody(nextBody);
  }

  async function review() {
    setChecking(true);
    try { setChecked({ title, body, report: await checkRedlinesApi(title, body) }); }
    catch (error) { onNotify(error instanceof Error ? error.message : "后端复核失败，请重试。"); }
    finally { setChecking(false); }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText([title, body].filter(Boolean).join("\n\n"));
      onNotify("已复制修改后文稿");
    } catch {
      onNotify("浏览器未允许复制，请选中文稿手动复制");
    }
  }

  return <section className="wb-content">
    <h1>文稿红线体检</h1>
    <div className="wb-checker">
      <section className="wb-panel" aria-label="文稿输入" style={{ display: "grid", gap: 16 }}>
        <div className="wb-chips">
          <button className="wb-chip" onClick={() => fill("留学申请", SAMPLE_BAD_DRAFT)}>填入反面待改样稿</button>
          <button className="wb-chip" onClick={() => fill(v1.exampleTitle, v1.exampleParagraphs.join("\n\n"))}>填入 V1 达标样稿</button>
          <button className="wb-chip" disabled={!title && !body} onClick={() => fill("", "")}>清空</button>
        </div>
        <label>文稿标题
          <input className="wb-field" value={title} onChange={event => setTitle(event.target.value)} />
        </label>
        <label>正文
          <textarea rows={18} placeholder="在这里粘贴口播正文" value={body} onChange={event => setBody(event.target.value)} />
        </label>
        <div className="wb-chips">
          <button className="wb-primary" disabled={!hasText} onClick={() => fill(autoCleanAiStyle(title), autoCleanAiStyle(body))}>
            一键清理 AI 书面词
          </button>
          <button className="wb-chip" disabled={!hasText} onClick={copy}>复制修改后文稿</button>
          {apiConnected && <button className="wb-chip" disabled={!body.trim() || checking} onClick={review}>
            {checking ? "复核中…" : "调用后端权威复核"}
          </button>}
        </div>
      </section>
      <section className="wb-panel" aria-label="实时体检结果">
        <header className="wb-chips" style={{ justifyContent: "space-between" }}>
          <h2>总分 {report.overallScore} / 100</h2><strong role="status">{result}</strong>
        </header>
        {authoritative && <div role="status"><strong>后端权威 4+1 复核 · {report.vetoCount} 项否决</strong>
          {authoritative.rewrite_instructions.length > 0 && <ul>{authoritative.rewrite_instructions.map((item, i) => <li key={i}>{item}</li>)}</ul>}
        </div>}
        <div className="wb-chips" style={{ color: "var(--text-muted)" }}>
          <span>正文 {charCount} 字</span><span>预计口播 {estimatedSeconds} 秒</span>
          <span>超过 25 字长句占比 {Math.round(longSentenceRatio * 100)}%</span>
        </div>
        {report.items.map(item => <article key={item.id} className="wb-check-item" data-status={item.status}>
          <header className="wb-chips" style={{ justifyContent: "space-between" }}>
            <strong>{item.name}</strong><span>{statusLabels[item.status]}</span>
          </header>
          <p style={{ color: "var(--text-secondary)" }}>{item.detail}</p>
          {item.matches.length > 0 && <div className="wb-chips" aria-label="命中词">
            {[...new Set(item.matches)].map(word => <span className="wb-chip" key={word}>{word}</span>)}
          </div>}
        </article>)}
      </section>
    </div>
  </section>;
}
