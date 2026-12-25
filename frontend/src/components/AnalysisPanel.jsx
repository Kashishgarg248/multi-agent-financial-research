import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { docName, scoreClass } from "../util.js";
import BarCompare from "./BarCompare.jsx";
import Gauge from "./Gauge.jsx";
import TrendChart from "./TrendChart.jsx";
import Icon, { Spinner } from "./Icons.jsx";
import PageModal from "./PageModal.jsx";
import PipelineView from "./PipelineView.jsx";
import { Skeleton } from "./Skeleton.jsx";

const RATIO_LABEL = {
  net_margin_pct: ["Net margin", "%", true], operating_margin_pct: ["Operating (EBIT) margin", "%", true], roe_pct: ["Return on equity", "%", true],
  roa_pct: ["Return on assets", "%", true], current_ratio: ["Current ratio", "x", true], debt_to_equity: ["Debt to equity", "x", false],
  interest_coverage: ["Interest coverage", "x", true], ocf_to_net_profit: ["Cash conversion (OCF / net profit)", "x", true],
  free_cash_flow: ["Free cash flow", "", true], revenue_growth_pct: ["Revenue growth", "%", true], net_profit_growth_pct: ["Net profit growth", "%", true],
  revenue_cagr_pct: ["Revenue CAGR (multi-year)", "%", true], net_profit_cagr_pct: ["Net profit CAGR (multi-year)", "%", true],
  effective_tax_rate_pct: ["Effective tax rate", "%", false], contingent_to_equity_pct: ["Contingent liabilities / equity", "%", false],
  total_debt_growth_pct: ["Total borrowings growth", "%", false], interest_expense_growth_pct: ["Finance cost growth", "%", false],
  cash_growth_pct: ["Cash growth", "%", true], ocf_growth_pct: ["Operating cash flow growth", "%", true],
};
const CHART = ["revenue", "profit_before_tax", "net_profit", "operating_cash_flow"];
const TREND_ORDER = ["revenue", "net_profit", "net_margin_pct", "eps", "operating_cash_flow", "total_assets", "total_equity"];
const TREND_NOTE = { table: "from a multi-year table", "two-point": "latest vs previous year", computed: "computed from the series above" };
const fmtNum = (v) => (v == null ? "-" : Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }));
const fmtRatio = (name, v) => {
  const u = RATIO_LABEL[name] ? RATIO_LABEL[name][1] : "";
  return u === "%" ? `${v.toFixed(1)}%` : u === "x" ? `${v.toFixed(2)}x` : fmtNum(v);
};
// Evidence quotes for rule flags look like "[p.4] row || [p.4] row"; split them into the original rows.
const rows = (q) => (q || "").split(" || ").map((x) => x.replace(/^\[p\.\d+\]\s*/, "")).filter(Boolean);

export default function AnalysisPanel({ docs, preset, notify, onAsk }) {
  const ready = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const [docId, setDocId] = useState(null);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [viewing, setViewing] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (preset && preset.ids && preset.ids.length) setDocId(preset.ids[0]); }, [preset]);
  useEffect(() => { if (docId == null || !ready.some((d) => d.id === docId)) setDocId(ready[0] ? ready[0].id : null); }, [ready]); // eslint-disable-line react-hooks/exhaustive-deps

  const load = useCallback(async () => {
    if (docId == null) return;
    try { setData(await api.getAnalysis(docId)); } catch (e) { notify("error", e.message); } finally { setLoading(false); }
  }, [docId, notify]);
  useEffect(() => { setLoading(true); setData(null); load(); }, [docId]); // eslint-disable-line react-hooks/exhaustive-deps

  const status = data && data.document.analysis_status;
  const running = status === "pending" || status === "running";
  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(load, 1200);
    return () => clearInterval(t);
  }, [running, load]);

  async function rerun() {
    setBusy(true);
    try { await api.reanalyze(docId); notify("success", "Analysis started."); await load(); } catch (e) { notify("error", e.message); } finally { setBusy(false); }
  }

  const figures = useMemo(() => {
    if (!data) return [];
    const by = {};
    data.metrics.forEach((m) => { (by[m.metric] = by[m.metric] || {})[m.period] = m; });
    return Object.values(by).map((p) => ({ cur: p.current, prev: p.previous })).filter((x) => x.cur);
  }, [data]);
  const kpis = useMemo(() => {
    if (!data) return [];
    const m = (k) => figures.find((f) => f.cur.metric === k && f.cur.confidence !== "low");
    const r = (n, p = "current") => data.ratios.find((x) => x.name === n && x.period === p);
    const fromMetric = (label, k, fmt = fmtNum) => {
      const f = m(k);
      if (!f) {                                    // not confidently found in the statements: use the multi-year table if there is one
        const t = data.trends.find((x) => x.metric === k && x.kind === "table");
        if (!t) return null;
        const last = t.points[t.points.length - 1], before = t.points[t.points.length - 2];
        const ch = before && before.value ? ((last.value - before.value) / Math.abs(before.value)) * 100 : null;
        return { label, value: fmt(last.value), unit: `${t.unit || ""} · ${last.label}, multi-year table`, change: ch, good: ch == null ? null : ch >= 0 };
      }
      const ch = f.prev && f.prev.value ? ((f.cur.value - f.prev.value) / Math.abs(f.prev.value)) * 100 : null;
      return { label, value: fmt(f.cur.value), unit: f.cur.unit, change: ch, good: ch == null ? null : ch >= 0 };
    };
    const fromRatio = (label, n, better) => {
      const c = r(n);
      if (!c) return null;
      const p = r(n, "previous");
      return { label, value: fmtRatio(n, c.value), unit: "", change: p ? c.value - p.value : null, diff: true, good: p ? (better ? c.value >= p.value : c.value <= p.value) : null };
    };
    return [fromMetric("Revenue", "revenue"), fromMetric("Net profit", "net_profit"), fromMetric("EPS (basic)", "eps"),
      fromRatio("Net margin", "net_margin_pct", true), fromRatio("Return on equity", "roe_pct", true), fromRatio("Debt to equity", "debt_to_equity", false),
      fromRatio("Revenue CAGR", "revenue_cagr_pct", true)].filter(Boolean);
  }, [data, figures]);
  const trendList = useMemo(() => (data ? TREND_ORDER.map((k) => data.trends.find((t) => t.metric === k)).filter(Boolean).slice(0, 6) : []), [data]);
  const chart = useMemo(() => {
    const units = new Set(figures.filter((f) => CHART.includes(f.cur.metric)).map((f) => f.cur.unit));
    if (units.size !== 1) return { items: [], unit: "" };
    return {
      unit: [...units][0] || "",
      items: CHART.map((k) => figures.find((f) => f.cur.metric === k)).filter((f) => f && f.cur.confidence !== "low" && f.cur.value != null)
        .map((f) => ({ label: f.cur.label, current: f.cur.value, previous: f.prev ? f.prev.value : null })),
    };
  }, [figures]);

  if (ready.length === 0) {
    return (
      <section className="card empty"><Icon name="chart" size={34} /><h3>Nothing to analyze yet</h3>
        <p className="muted">Upload a PDF in the Documents tab. When it is indexed, the Extraction and Red Flag agents run automatically.</p></section>
    );
  }

  const flags = data ? data.red_flags : [];
  const core = data && data.runs.find((r) => r.agent === "extraction");
  const cs = core && core.summary;
  const open = (page, exact) => setViewing({ page, exact, title: docName(data.document) });

  return (
    <div className="stack">
      <section className="card">
        <div className="section-head">
          <div className="doc-select"><label className="field"><span>Document</span>
            <select value={docId ?? ""} onChange={(e) => setDocId(Number(e.target.value))} aria-label="Document to analyze">
              {ready.map((d) => <option key={d.id} value={d.id}>{docName(d)}</option>)}
            </select></label></div>
          <div className="row">
            <button onClick={() => onAsk({ text: "What are the red flags?", docIds: [docId] })} disabled={!data}><Icon name="sparkles" size={16} /> Ask the assistant</button>
            <button onClick={rerun} disabled={busy || running || !data}>{busy || running ? <><Spinner small /> Running...</> : <>Re-run analysis</>}</button>
          </div>
        </div>
        {loading || !data ? <Skeleton h={120} /> : <PipelineView runs={data.runs} analysisStatus={status} detail={data.document.analysis_detail} />}
        {data && ["failed", "partial"].includes(data.document.analysis_status) && <p className="err-text">{data.document.analysis_detail}</p>}
      </section>

      {data && (running ? (
        <div className="loading-card" role="status"><Spinner /><div><strong>The agents are analyzing this document...</strong><div className="muted small">{data.document.analysis_detail}</div></div></div>
      ) : (
        <>
          <div className="kpis">
            <div className="kpi"><b>{cs ? `${cs.core_found}/${cs.core_total}` : "-"}</b><small>Core figures found</small></div>
            <div className="kpi"><b>{data.ratios.filter((r) => r.period === "current").length}</b><small>Ratios calculated</small></div>
            <div className={`kpi ${flags.some((f) => f.severity === "high") ? "bad" : flags.length ? "ok" : "good"}`}><b>{flags.length}</b><small>Red flags ({flags.filter((f) => f.severity === "high").length} high)</small></div>
            <div className="kpi"><b>{data.metrics.filter((m) => m.confidence === "low").length}</b><small>Low-confidence figures</small></div>
          </div>

          {kpis.length > 0 && (
            <section className="card">
              <h3>Key performance numbers</h3>
              <div className="kpi-strip">{kpis.map((k) => (
                <div className="perf" key={k.label}>
                  <small>{k.label}</small><b>{k.value}</b>
                  <span className="muted small">{k.unit}</span>
                  {k.change != null && <span className={`delta ${k.good ? "up" : "down"}`}>{k.change >= 0 ? "▲" : "▼"} {k.diff ? `${Math.abs(k.change).toFixed(2)} pts` : `${Math.abs(k.change).toFixed(1)}%`} vs prev.</span>}
                </div>))}</div>
            </section>
          )}

          {trendList.length > 0 && (
            <section className="card">
              <h3>Trends <span className="muted small">revenue, profit and margins over time</span></h3>
              <div className="trends">{trendList.map((t) => (
                <TrendChart key={t.metric} title={t.label} unit={t.unit} points={t.points} note={TREND_NOTE[t.kind]}
                  source={t.page ? `p.${t.page}` : null} onSource={() => open(t.page, t.quote)} />))}</div>
              {!data.trends.some((t) => t.kind === "table") && <p className="muted small">No multi-year summary table was found, so the charts compare the latest year with the previous year. A "Five year summary" table gives longer trends.</p>}
            </section>
          )}

          <section className="card">
            <h3>Red flags</h3>
            {flags.length === 0 ? <p className="muted"><Icon name="check" size={16} /> No red flags were detected by the ratio rules or the text scan.</p> : (
              <ul className="flag-list">{flags.map((f, i) => (
                <li key={i} className={`flag ${f.severity}`}>
                  <div className="flag-head"><span className={`sev ${f.severity}`}>{f.severity}</span><strong>{f.category.replace(/_/g, " ")}</strong>
                    <span className="tag">{f.detected_by === "rule" ? "ratio rule" : "text scan"}</span>
                    {f.page && <button className="link small" onClick={() => open(f.page, rows(f.quote))}>View p.{f.page}</button>}</div>
                  <p>{f.description}</p>
                  {f.quote && <pre className="evidence">{rows(f.quote).join("\n")}</pre>}
                </li>))}</ul>
            )}
            <p className="muted small">Thresholds are rules of thumb and suit non-financial companies better than banks.</p>
          </section>

          <section className="card">
            <h3>Key figures read from the financial statements</h3>
            {figures.length === 0 ? (
              <p className="muted">No figures were found. The statements may not be laid out as tables in this PDF. Try <b>View full page</b> in the Search tab on a statement page.</p>
            ) : (
              <>
                {chart.items.length > 0 && <BarCompare items={chart.items} unit={chart.unit} />}
                <div className="table-wrap"><table>
                  <thead><tr><th>Figure</th><th className="num">Latest year</th><th className="num">Previous year</th><th>Unit</th><th>Source</th><th>Confidence</th></tr></thead>
                  <tbody>{figures.map(({ cur, prev }) => (
                    <tr key={cur.metric}>
                      <td><strong>{cur.label}</strong>{cur.warning && <div className="err-text">{cur.warning}</div>}</td>
                      <td className="num">{fmtNum(cur.value)}</td><td className="num">{prev ? fmtNum(prev.value) : "-"}</td>
                      <td>{cur.unit || <span className="muted">unknown</span>}</td>
                      <td><button className="link" onClick={() => open(cur.page, cur.quote)} title={cur.quote}>p.{cur.page}</button> <span className="muted small">{cur.basis}</span></td>
                      <td><span className={`conf ${cur.confidence}`}>{cur.confidence}</span></td>
                    </tr>))}</tbody>
                </table></div>
                <p className="muted small">Each figure keeps its page and the original table row; click the page to see it highlighted. Low-confidence figures are excluded from ratios.</p>
              </>
            )}
          </section>

          {data.faithfulness && (
            <section className="card faith">
              <div className="faith-head">
                <Gauge value={data.faithfulness.faithfulness_pct || 0} label="Source faithfulness" hint="Every figure, trend value and flag is re-checked against the document text" />
                <div>
                  <h3>Source faithfulness audit</h3>
                  <p className="muted small">Every stored figure, trend value and red-flag evidence row is re-checked against the document's own text. Nothing relies on the agents' bookkeeping.</p>
                  <ul className="faith-list">
                    <li><b>{data.faithfulness.figures.quote_on_page}/{data.faithfulness.figures.total}</b> figure rows found on their stated page</li>
                    <li><b>{data.faithfulness.figures.number_in_quote}/{data.faithfulness.figures.total}</b> figure numbers found in their row</li>
                    {data.faithfulness.trends.total > 0 && <li><b>{data.faithfulness.trends.quote_on_page}/{data.faithfulness.trends.total}</b> trend values traceable to the summary table</li>}
                    <li><b>{data.faithfulness.flags.evidenced}/{data.faithfulness.flags.total}</b> red flags with evidence found on the page</li>
                  </ul>
                  {data.faithfulness.failures.length > 0 && <ul className="faith-fail">{data.faithfulness.failures.map((f, i) => <li key={i}>{f.item} (p.{f.page}): {f.problem}</li>)}</ul>}
                </div>
              </div>
            </section>
          )}

          <section className="card">
            <h3>Ratios <span className="muted small">calculated by the software, never by an AI</span></h3>
            {data.ratios.length === 0 ? <p className="muted">Not enough reliable figures to calculate ratios.</p> : (
              <div className="table-wrap"><table>
                <thead><tr><th>Ratio</th><th className="num">Latest</th><th className="num">Previous</th><th>Formula</th></tr></thead>
                <tbody>{Object.keys(RATIO_LABEL).filter((n) => data.ratios.some((r) => r.name === n && r.period === "current")).map((n) => {
                  const cur = data.ratios.find((r) => r.name === n && r.period === "current");
                  const prev = data.ratios.find((r) => r.name === n && r.period === "previous");
                  const better = prev && (RATIO_LABEL[n][2] ? cur.value > prev.value : cur.value < prev.value);
                  return (
                    <tr key={n}><td><strong>{RATIO_LABEL[n][0]}</strong></td>
                      <td className={`num ${prev ? (better ? "up" : "down") : ""}`}>{fmtRatio(n, cur.value)}{prev && (better ? " ▲" : cur.value === prev.value ? "" : " ▼")}</td>
                      <td className="num">{prev ? fmtRatio(n, prev.value) : "-"}</td><td><code>{cur.formula}</code></td></tr>);
                })}</tbody>
              </table></div>
            )}
          </section>
        </>
      ))}
      {viewing && <PageModal docId={docId} page={viewing.page} title={viewing.title} exact={viewing.exact} onClose={() => setViewing(null)} />}
    </div>
  );
}
