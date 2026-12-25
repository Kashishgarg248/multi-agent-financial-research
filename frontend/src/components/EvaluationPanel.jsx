import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { docName, fmtSeconds, scoreClass } from "../util.js";
import Gauge from "./Gauge.jsx";
import Icon, { Spinner } from "./Icons.jsx";

const STAGE_COLORS = { validate: "#7aa7e6", parse: "#2b6fd6", chunk: "#1d4478", embed: "#8e6fd6", index: "#3aa776" };
const EXAMPLE = "total borrowings | 12\nrevenue from operations | 5";
const TRUTH_EXAMPLE = "revenue | current | 153670\nnet profit | previous | 26233\ntotal assets | 125000 | Infosys";

const Bar = ({ value }) => (
  <div className="metric-bar"><div className="bar"><div className="bar-fill" style={{ width: `${value}%` }} /></div><small>{value}%</small></div>
);

function save(content, type, filename) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export default function EvaluationPanel({ docs, preset, notify }) {
  const indexed = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const [selected, setSelected] = useState([]);
  const [perDoc, setPerDoc] = useState(25);
  const [custom, setCustom] = useState("");
  const [truth, setTruth] = useState("");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);
  const [body, setBody] = useState(null);
  const [opening, setOpening] = useState(false);

  useEffect(() => {
    setSelected((prev) => {
      const valid = prev.filter((id) => indexed.some((d) => d.id === id));
      return valid.length ? valid : indexed.map((d) => d.id);
    });
  }, [indexed]);

  useEffect(() => { if (preset && preset.ids && preset.ids.length) setSelected(preset.ids); }, [preset]);

  const toggle = (id) => setSelected((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));

  async function run() {
    if (!selected.length) return notify("error", "Choose at least one indexed document.");
    const req = { doc_ids: selected, queries_per_doc: perDoc, custom_text: custom, truth_text: truth };
    setRunning(true);
    try {
      setResult(await api.runEvaluation(req));
      setBody(req);
    } catch (e) {
      notify("error", e.message);
    } finally {
      setRunning(false);
    }
  }

  async function fillTemplate() {
    if (truth.trim() && !window.confirm("Replace the true figures you typed with a new sheet?")) return;
    try { setTruth((await api.truthTemplate(selected)).text); notify("success", "Fill in the values from the PDF, then run the evaluation."); } catch (e) { notify("error", e.message); }
  }

  async function report(download) {
    setOpening(true);
    try {
      const html = await api.evaluationReportHtml(body);
      if (download) save(html, "text/html", "agent-performance-evaluation-report.html");
      else window.open(URL.createObjectURL(new Blob([html], { type: "text/html" })), "_blank");
    } catch (e) {
      notify("error", e.message);
    } finally {
      setOpening(false);
    }
  }

  if (indexed.length === 0) {
    return (
      <section className="card empty">
        <Icon name="chart" size={34} />
        <h3>Nothing to evaluate yet</h3>
        <p className="muted">Upload a PDF in the Documents tab and wait until it shows Indexed.</p>
      </section>
    );
  }

  const s = result && result.summary;
  const kpis = s && [
    ["Success rate", `${s.success_rate}%`], ["Avg processing time", s.avg_total_s == null ? "-" : fmtSeconds(s.avg_total_s)],
    ["Parsing speed", s.avg_pages_per_s == null ? "-" : `${s.avg_pages_per_s} pages/s`], ["Pages / chunks", `${s.pages} / ${s.chunks}`],
    ["Hit@1", `${s.hit1}%`], ["Hit@5", `${s.hit5}%`], ["MRR", s.mrr], ["Avg search time", `${s.avg_ms} ms`],
    ...(s.core_coverage != null ? [["Core figures found", `${s.core_coverage}%`]] : []),
    ...(s.source_faithfulness != null ? [["Source faithfulness", `${s.source_faithfulness}%`]] : []),
    ...(s.extraction_accuracy != null ? [["Extraction accuracy", `${s.extraction_accuracy}%`]] : []),
  ];

  return (
    <div className="stack">
      <section className="card">
        <h3>Agent performance evaluation</h3>
        <p className="muted small">
          Measures the Document Agent (speed, parsing quality) and the retrieval it produces (does the right page come back?).
          Test queries are generated automatically from each document, and you can add your own.
        </p>
        <div className="doc-picks">
          {indexed.map((d) => (
            <label key={d.id} className={selected.includes(d.id) ? "pick on" : "pick"}>
              <input type="checkbox" checked={selected.includes(d.id)} onChange={() => toggle(d.id)} />
              {docName(d)}
            </label>
          ))}
        </div>
        <div className="eval-controls">
          <label className="field"><span>Test queries per document: <b>{perDoc}</b></span>
            <input type="range" min="10" max="60" step="5" value={perDoc} onChange={(e) => setPerDoc(Number(e.target.value))} /></label>
          <label className="field grow"><span>Custom test cases (optional), one per line: <code>query | page</code></span>
            <textarea rows="3" value={custom} onChange={(e) => setCustom(e.target.value)} placeholder={EXAMPLE} /></label>
        </div>
        <div className="truth-tools">
          <button onClick={fillTemplate} disabled={!selected.length}>Create a fill-in sheet from the selected documents</button>
          <span className="muted small">It shows the page where each figure was found, with the value left empty for you to check in the PDF.</span>
        </div>
        <label className="field truth"><span>True figures to measure extraction accuracy (optional), one per line: <code>figure | current or previous | value | company</code></span>
          <textarea rows="3" value={truth} onChange={(e) => setTruth(e.target.value)} placeholder={TRUTH_EXAMPLE} /></label>
        <button className="primary" onClick={run} disabled={running}>
          {running ? <><Spinner small /> Running evaluation...</> : <><Icon name="play" size={16} /> Run evaluation</>}
        </button>
      </section>

      {running && (
        <div className="loading-card" role="status"><Spinner /><div><strong>Evaluating...</strong>
          <div className="muted small">Generating test queries and measuring search speed and accuracy.</div></div></div>
      )}

      {result && !running && (
        <>
          <div className="eval-actions">
            <button className="primary" onClick={() => report(false)} disabled={opening}><Icon name="external" size={16} /> Open report</button>
            <button onClick={() => report(true)} disabled={opening}><Icon name="download" size={16} /> Download report (HTML)</button>
            <button onClick={() => save(JSON.stringify(result, null, 2), "application/json", "evaluation-results.json")}><Icon name="download" size={16} /> Data (JSON)</button>
            <span className="muted small">In the opened report use Print &gt; Save as PDF.</span>
          </div>

          <section className="card gauges-card">
            <h3>Headline scores</h3>
            <div className="gauges">
              <Gauge value={s.success_rate} label="Indexing success" hint="Share of selected documents indexed without errors" />
              <Gauge value={s.hit1} label="Hit@1" hint="Correct page ranked first" />
              <Gauge value={s.hit5} label="Hit@5" hint="Correct page in the top 5" />
              <Gauge value={s.mrr * 100} label="MRR" hint="Mean reciprocal rank (x100)" />
              {s.source_faithfulness != null && <Gauge value={s.source_faithfulness} label="Source faithfulness" hint="Figures and flags traceable to the document text" />}
              {s.core_coverage != null && <Gauge value={s.core_coverage} label="Core figures found" hint="Share of the 10 core figures the Extraction Agent found" />}
              {s.extraction_accuracy != null && <Gauge value={s.extraction_accuracy} label="Extraction accuracy" hint="Correct figures among the values you supplied" />}
            </div>
            <p className="muted small gauge-note">Green is 90% or more, amber 70% or more.</p>
          </section>
          <div className="kpis">{kpis.map(([k, v]) => <div className="kpi" key={k}><b>{v}</b><small>{k}</small></div>)}</div>

          <section className="card">
            <h3>Recommendations</h3>
            <ul className="recs">{result.recommendations.map((r, i) => <li key={i} className={r.level}>{r.text}</li>)}</ul>
          </section>

          <section className="card">
            <h3>Ingestion performance</h3>
            <div className="table-wrap"><table>
              <thead><tr><th>Document</th><th>Status</th><th className="num">Pages</th><th className="num">Total</th><th className="num">Pages/s</th><th>Time split</th></tr></thead>
              <tbody>{result.ingestion.map((i) => {
                const total = i.timings.total || 0;
                return (
                  <tr key={i.doc_id}>
                    <td><strong>{i.label}</strong></td><td>{i.status}</td><td className="num">{i.pages}</td>
                    <td className="num">{i.total_s == null ? "-" : fmtSeconds(i.total_s)}</td><td className="num">{i.pages_per_s ?? "-"}</td>
                    <td><div className="stack-bar">{Object.keys(STAGE_COLORS).map((k) => (
                      <i key={k} title={`${k}: ${i.timings[k] ?? 0}s`} style={{ width: `${total ? ((i.timings[k] || 0) / total) * 100 : 0}%`, background: STAGE_COLORS[k] }} />))}</div></td>
                  </tr>);
              })}</tbody>
            </table></div>
            <p className="legend">{Object.entries(STAGE_COLORS).map(([k, c]) => <span key={k}><i style={{ background: c }} />{k}</span>)}</p>
          </section>

          <section className="card">
            <h3>Parsing quality</h3>
            <div className="table-wrap"><table>
              <thead><tr><th>Document</th><th className="num">Text coverage</th><th className="num">Words/page</th><th className="num">Table rows</th><th className="num">Avg chunk</th><th className="num">Sections</th></tr></thead>
              <tbody>{result.parsing.map((p) => (
                <tr key={p.doc_id}><td><strong>{p.label}</strong></td>
                  <td className="num">{p.text_coverage_pct}% ({p.pages_with_text}/{p.pages})</td><td className="num">{p.words_per_page}</td>
                  <td className="num">{p.table_rows}</td><td className="num">{p.avg_chunk_words} words</td><td className="num">{p.section_coverage_pct}%</td></tr>))}</tbody>
            </table></div>
          </section>

          {result.extraction && (
            <section className="card">
              <h3>Extraction and Red Flag agents</h3>
              <div className="table-wrap"><table>
                <thead><tr><th>Document</th><th className="num">Core figures</th><th className="num">Confidence H / M / L</th><th className="num">Faithfulness</th><th className="num">Trend series</th><th className="num">Ratios</th><th className="num">Red flags (H / M / L)</th></tr></thead>
                <tbody>{result.extraction.per_doc.map((e) => (
                  <tr key={e.doc_id}><td><strong>{e.label}</strong></td><td className="num">{e.core_found}/{e.core_total} ({e.core_coverage_pct}%)</td>
                    <td className="num">{e.confidence.high} / {e.confidence.medium} / {e.confidence.low}</td><td className="num">{e.faithfulness_pct}%</td><td className="num">{e.trend_series}</td>
                    <td className="num">{e.ratios}</td><td className="num">{e.flags.total} ({e.flags.high} / {e.flags.medium} / {e.flags.low})</td></tr>))}</tbody>
              </table></div>
              {result.extraction.accuracy ? (
                <>
                  <h4>Accuracy against your values: {result.extraction.accuracy.correct}/{result.extraction.accuracy.cases} ({result.extraction.accuracy.accuracy_pct}%)</h4>
                  <div className="table-wrap"><table>
                    <thead><tr><th>Document</th><th>Figure</th><th>Period</th><th className="num">Expected</th><th className="num">Extracted</th><th>Result</th></tr></thead>
                    <tbody>{result.extraction.accuracy.rows.map((x, i) => (
                      <tr key={i}><td>{x.doc}</td><td>{x.label}</td><td>{x.period}</td><td className="num">{x.expected.toLocaleString()}</td>
                        <td className="num">{x.got == null ? "-" : x.got.toLocaleString()}</td><td><span className={`conf ${x.correct ? "high" : "low"}`}>{x.correct ? "correct" : "wrong or missing"}</span></td></tr>))}</tbody>
                  </table></div>
                </>
              ) : <p className="muted small">Add true figures above to measure accuracy. Coverage, confidence and traceability are measured automatically.</p>}
            </section>
          )}

          <section className="card">
            <h3>Retrieval accuracy</h3>
            <div className="table-wrap"><table>
              <thead><tr><th>Document</th><th className="num">Queries</th><th>Hit@1</th><th>Hit@3</th><th>Hit@5</th><th className="num">MRR</th><th className="num">Avg ms</th></tr></thead>
              <tbody>{[...result.retrieval.per_doc, { label: "Overall", doc_id: "all", ...result.retrieval.overall }].map((d) => (
                <tr key={d.doc_id} className={d.doc_id === "all" ? "total-row" : ""}><td><strong>{d.label}</strong></td><td className="num">{d.queries}</td>
                  <td><Bar value={d.hit1} /></td><td><Bar value={d.hit3} /></td><td><Bar value={d.hit5} /></td>
                  <td className="num">{d.mrr}</td><td className="num">{d.avg_ms}</td></tr>))}</tbody>
            </table></div>

            {result.retrieval.failures.length > 0 && (
              <details><summary>Queries where the correct page was not ranked first ({result.retrieval.failures.length})</summary>
                <div className="table-wrap"><table>
                  <thead><tr><th>Document</th><th>Query</th><th className="num">Expected page</th><th className="num">Rank</th><th>Top result</th></tr></thead>
                  <tbody>{result.retrieval.failures.map((f, i) => (
                    <tr key={i}><td>{f.doc}</td><td>{f.query}</td><td className="num">{f.expected_page}</td><td className="num">{f.rank || "not found"}</td><td>{f.top || "-"}</td></tr>))}</tbody>
                </table></div></details>
            )}

            {result.retrieval.custom && (
              <>
                <h4>Your custom test cases</h4>
                <p className="muted small">{result.retrieval.custom.queries} cases · Hit@1 {result.retrieval.custom.hit1}% · Hit@5 {result.retrieval.custom.hit5}% · MRR {result.retrieval.custom.mrr}</p>
                <div className="table-wrap"><table>
                  <thead><tr><th>Query</th><th className="num">Expected page</th><th className="num">Rank</th><th>Top result</th></tr></thead>
                  <tbody>{result.retrieval.custom.cases.map((c, i) => (
                    <tr key={i}><td>{c.query}</td><td className="num">{c.page}</td><td className="num">{c.rank || "not found"}</td><td>{c.top || "-"}</td></tr>))}</tbody>
                </table></div>
              </>
            )}
          </section>
        </>
      )}
    </div>
  );
}
