import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import CompareTable from "./CompareTable.jsx";
import DocPicker from "./DocPicker.jsx";
import Icon, { Spinner } from "./Icons.jsx";
import PageModal from "./PageModal.jsx";
import { CiteButton, RichText, Verification } from "./Rich.jsx";

const LEVEL = { High: "bad", Elevated: "work", Moderate: "work", Low: "ok" };

function Structure({ items, brief }) {
  return (
    <ol className="structure">
      {items.map((s) => (
        <li key={s.id} className={s.status}>
          <b>{s.title}</b>
          <span className={s.status === "implemented" ? "chip ok" : "chip work"}>{s.status === "implemented" ? "ready" : `planned · milestone ${s.milestone}`}</span>
          {!brief && <p className="muted small">{s.description}</p>}
        </li>
      ))}
    </ol>
  );
}

function Summary({ section, sources, onCite }) {
  return (
    <div className="stack-tight">
      {section.blocks.map((b, i) => (
        <article key={i} className="report-block">
          <h4>{b.heading}{b.level && <span className={`chip ${LEVEL[b.level] || "ok"}`} title="Based on the number and severity of red flags found">Red-flag level: {b.level}</span>}</h4>
          {b.prose
            ? <><RichText text={b.prose.text} sources={sources} onCite={onCite} /><p className="muted small"><Icon name="sparkles" size={12} /> Written by the AI from the findings below, then checked against the sources.</p></>
            : <RichText text={b.items.map((x) => `- ${x.text}`).join("\n")} sources={sources} onCite={onCite} />}
        </article>
      ))}
    </div>
  );
}

function Financials({ section, sources, onCite, warnings }) {
  return (
    <div className="stack-tight">
      {section.tables.map((t) => (
        <article key={t.document_id} className="report-block">
          <h4>{t.heading}{t.unit_note && <small className="muted"> · amounts in {t.unit_note}</small>}{t.basis && <span className="tag">{t.basis}</span>}</h4>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Statement line</th><th className="num">Latest</th><th className="num">Previous</th><th className="num">Change</th><th className="num">Page</th><th>Source</th></tr></thead>
              <tbody>
                {t.statement_lines.map((r) => (
                  <tr key={r.label}><td>{r.label}</td><td className="num">{r.current}</td><td className="num">{r.previous}</td>
                    <td className={`num ${r.change.startsWith("+") ? "up" : r.change.startsWith("-") && r.change !== "-" ? "down" : ""}`}>{r.change}</td>
                    <td className="num">{r.page}</td><td>{r.source_ids.map((id) => <CiteButton key={id} id={id} sources={sources} onCite={onCite} />)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Ratio</th><th className="num">Latest</th><th className="num">Previous</th><th>Calculation</th><th>Source</th></tr></thead>
              <tbody>
                {t.ratios.map((r) => (
                  <tr key={r.label}><td>{r.label}</td><td className="num">{r.current}</td><td className="num">{r.previous}</td><td><code>{r.formula}</code></td>
                    <td>{r.source_ids.map((id) => <CiteButton key={id} id={id} sources={sources} onCite={onCite} />)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </article>
      ))}
      {section.side_by_side && (
        <article className="report-block">
          <h4>Side by side</h4>
          <CompareTable data={{ columns: section.side_by_side.columns, sections: section.side_by_side.sections, insights: [], warnings, sources }} onCite={onCite} compact />
        </article>
      )}
    </div>
  );
}

const SEV = { HIGH: "bad", MEDIUM: "work", LOW: "ok" };
const strip = (t) => t.replace(/\s*\[S\d+\]/g, "");

function RedFlags({ section, sources, onCite }) {
  return (
    <div className="stack-tight">
      <p className="muted small">{section.method}</p>
      {section.blocks.map((b) => (
        <article key={b.document_id} className="report-block">
          <h4>{b.heading}{b.level && <span className={`chip ${LEVEL[b.level] || "ok"}`}>Red-flag level: {b.level}</span>}</h4>
          <RichText text={[...b.summary, ...b.auditor].map((x) => `- ${x.text}`).join("\n")} sources={sources} onCite={onCite} />
          {b.rows.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Severity</th><th>Theme</th><th>Finding</th><th className="num">Page</th><th>Source</th></tr></thead>
                <tbody>
                  {b.rows.map((r, i) => (
                    <tr key={i}><td><span className={`chip ${SEV[r.severity.toUpperCase()] || ""}`}>{r.severity}</span></td><td>{r.category}</td><td>{r.description}</td>
                      <td className="num">{r.page ?? "-"}</td><td>{r.source_ids.map((id) => <CiteButton key={id} id={id} sources={sources} onCite={onCite} />)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </article>
      ))}
    </div>
  );
}

function Outlook({ section, sources, onCite }) {
  const list = (items) => <RichText text={items.map((x) => `- ${x.text}`).join("\n")} sources={sources} onCite={onCite} />;
  return (
    <div className="stack-tight">
      <p className="compare-warn outlook-note"><Icon name="info" size={14} /> {section.note}</p>
      {section.blocks.map((b) => (
        <article key={b.document_id} className="report-block">
          <h4>{b.heading}</h4>
          <h5>What the report says about the future</h5>
          {b.stated.length ? list(b.stated) : <p className="muted small">{b.stated_empty}</p>}
          {b.watch.length > 0 && <><h5>To monitor: weakened measures and open red flags</h5>{list(b.watch)}</>}
          {b.strengths.length > 0 && <><h5>Strengthened</h5>{list(b.strengths)}</>}
          {b.track_record.length > 0 && <><h5>Track record over the years shown</h5>{list(b.track_record)}</>}
        </article>
      ))}
    </div>
  );
}

function Completeness({ c }) {
  return (
    <div className="completeness" aria-label="Report completeness">
      {Object.entries(c.sections).map(([id, s]) => (
        <span key={id} className={s.applicable === false ? "chip" : s.filled ? "chip ok" : "chip bad"} title={`${s.items} item${s.items === 1 ? "" : "s"}`}>
          {s.applicable === false ? "n/a" : s.filled ? "✓" : "✗"} {s.title}
        </span>
      ))}
    </div>
  );
}

function Report({ rep, onCite }) {
  const sec = Object.fromEntries(rep.sections.map((x) => [x.id, x]));
  const cc = sec.company_comparison;
  const cmpData = cc && cc.applicable ? { ...cc, insights: cc.insights.map((i, k) => ({ key: String(k), text: strip(i.text), source_ids: i.source_ids })), sources: rep.sources } : null;
  return (
    <section className="card report">
      <header className="report-head">
        <div>
          <h3>{rep.title}</h3>
          <p className="muted small">Generated {rep.generated_at} · {rep.documents.map((d) => d.label).join(", ")}</p>
          <div className="msg-meta"><Verification v={rep.verification} /></div>
          {rep.completeness && <Completeness c={rep.completeness} />}
        </div>
        <div className="row-flex">
          <a className="chip-btn primary-lite" href={api.reportDownloadUrl(rep.id, "pdf")} download><Icon name="download" size={14} /> PDF</a>
          <a className="chip-btn" href={api.reportDownloadUrl(rep.id, "html")} download><Icon name="download" size={14} /> HTML</a>
          <a className="chip-btn" href={api.reportDownloadUrl(rep.id, "md")} download><Icon name="download" size={14} /> Markdown</a>
        </div>
      </header>
      {rep.warnings.length > 0 && <ul className="compare-warn">{rep.warnings.map((w, i) => <li key={i}><span className="warn-dot">!</span>{w}</li>)}</ul>}
      <h3 className="report-h">{sec.executive_summary.title}</h3>
      <Summary section={sec.executive_summary} sources={rep.sources} onCite={onCite} />
      <h3 className="report-h">{sec.key_financials.title}</h3>
      <Financials section={sec.key_financials} sources={rep.sources} onCite={onCite} warnings={[]} />
      <h3 className="report-h">{sec.red_flags.title}</h3>
      <RedFlags section={sec.red_flags} sources={rep.sources} onCite={onCite} />
      <h3 className="report-h">{cc.title}</h3>
      {cmpData ? <CompareTable data={cmpData} onCite={onCite} /> : <p className="muted small">{cc.note}</p>}
      <h3 className="report-h">{sec.outlook.title}</h3>
      <Outlook section={sec.outlook} sources={rep.sources} onCite={onCite} />
      <h3 className="report-h">References</h3>
      <ul className="source-list">
        {rep.sources.map((s) => (
          <li key={s.id}><button className="cite" onClick={() => onCite(s)}>{s.id.slice(1)}</button><div className="grow"><b>{s.label}</b><code>{s.snippet}</code></div></li>
        ))}
      </ul>
      <p className="muted small">{rep.disclaimer}</p>
    </section>
  );
}

function Validation({ res }) {
  return (
    <section className="card">
      <div className="row-between">
        <h3>End-to-end validation</h3>
        <span className={res.summary.all_passed ? "chip ok" : "chip bad"}>{res.summary.passed}/{res.summary.total} checks passed</span>
      </div>
      <ul className="checks">
        {res.checks.map((c) => (
          <li key={c.id} className={c.passed ? "pass" : "fail"}>
            <Icon name={c.passed ? "check" : "alert"} size={15} />
            <div><b>{c.title}</b><p className="muted small">{c.detail}</p></div>
            <span className="tag">{c.area}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function ReportPanel({ sessionId, docs, preset, notify, assistantMode }) {
  const indexed = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const [selected, setSelected] = useState([]);
  const [title, setTitle] = useState("");
  const [polish, setPolish] = useState(false);
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState(null);
  const [saved, setSaved] = useState([]);
  const [viewing, setViewing] = useState(null);
  const [validation, setValidation] = useState(null);
  const [validating, setValidating] = useState(false);

  const loadSaved = () => api.listReports(sessionId).then(setSaved).catch(() => {});
  useEffect(() => { setReport(null); loadSaved(); }, [sessionId]);
  useEffect(() => { setSelected((prev) => { const v = prev.filter((id) => indexed.some((d) => d.id === id)); return v.length ? v : indexed.slice(0, 1).map((d) => d.id); }); }, [indexed]);
  useEffect(() => { if (preset && preset.ids && preset.ids.length) setSelected(preset.ids); }, [preset]);

  async function generate() {
    if (!selected.length) return notify("error", "Choose at least one indexed document.");
    setBusy(true);
    try {
      const rep = await api.createReport(sessionId, { doc_ids: selected, title, ai_polish: polish });
      setReport(rep);
      loadSaved();
      notify("success", "Report generated.");
    } catch (err) { notify("error", err.message); } finally { setBusy(false); }
  }
  async function validate() {
    if (!selected.length) return notify("error", "Choose at least one indexed document.");
    setValidating(true);
    try { setValidation(await api.e2eValidate(selected)); } catch (err) { notify("error", err.message); } finally { setValidating(false); }
  }
  async function open(id) { try { setReport(await api.getReport(id)); } catch (err) { notify("error", err.message); } }
  async function remove(id) {
    try { await api.deleteReport(id); if (report && report.id === id) setReport(null); loadSaved(); } catch (err) { notify("error", err.message); }
  }

  if (indexed.length === 0) {
    return (
      <section className="card empty">
        <Icon name="file" size={34} /><h3>No documents to report on</h3>
        <p className="muted">Upload a report in the Documents tab and wait until it shows Indexed.</p>
      </section>
    );
  }
  return (
    <div className="stack">
      <section className="card">
        <h3>Generate a report</h3>
        <p className="muted small">Builds an executive summary and a key-financials section from the extracted figures. Every sentence and table row carries a citation, and the whole report is checked before it is shown.</p>
        <DocPicker docs={indexed} selected={selected} onChange={setSelected} label="Companies to include (1 to 6)" />
        <div className="report-form">
          <label className="field grow"><span>Title (optional)</span><input value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} placeholder="Financial research report" /></label>
          {assistantMode === "ai" && <label className="pick"><input type="checkbox" checked={polish} onChange={(e) => setPolish(e.target.checked)} /> Polish summary with AI</label>}
          <button className="chip-btn" onClick={validate} disabled={validating || !selected.length} title="Runs every agent and checks collaboration, extraction, citations and the report">{validating ? <><Spinner small /> Validating...</> : <><Icon name="shield" size={14} /> Validate end-to-end</>}</button>
          <button className="primary" onClick={generate} disabled={busy || !selected.length}>{busy ? <><Spinner small /> Building...</> : <><Icon name="file" size={16} /> Generate report</>}</button>
        </div>
      </section>

      {validation && <Validation res={validation} />}

      <div className="report-layout">
        <div className="stack">
          {report ? <Report rep={report} onCite={setViewing} /> : (
            <section className="card"><h3>Report structure</h3><p className="muted small">What every report contains. Choose one company, or several to include the comparison.</p><Structure items={[
              { id: "executive_summary", title: "Executive summary", status: "implemented", description: "Headline performance, profitability, balance sheet, cash and red-flag level for each company." },
              { id: "key_financials", title: "Key financials", status: "implemented", description: "Statement lines and ratios for the latest and previous year, each with its page and calculation." },
              { id: "red_flags", title: "Red flags", status: "implemented", description: "Every flag by severity with page and evidence, and a statement on the auditor's report." },
              { id: "company_comparison", title: "Company comparison", status: "implemented", description: "Scorecard, side-by-side measures, momentum and indexed trends (two or more companies)." },
              { id: "outlook", title: "Outlook", status: "implemented", description: "What each report says about the future and what strengthened or weakened. Never a forecast." },
              { id: "references", title: "References", status: "implemented", description: "Every citation with its page and the verbatim line." },
            ]} /></section>
          )}
        </div>
        <aside className="card saved">
          <h3>Saved reports</h3>
          {saved.length === 0 && <p className="muted small">Reports you generate are kept here for this session.</p>}
          <ul>
            {saved.map((r) => (
              <li key={r.id} className={report && report.id === r.id ? "on" : ""}>
                <button className="link" onClick={() => open(r.id)}>{r.title}</button>
                <small className="muted">{r.created_at}</small>
                <button className="icon-btn danger" onClick={() => remove(r.id)} aria-label={`Delete ${r.title}`}><Icon name="trash" size={15} /></button>
              </li>
            ))}
          </ul>
          {report && <><h4>Sections</h4><Structure items={report.structure} brief /></>}
        </aside>
      </div>
      {viewing && <PageModal docId={viewing.document_id} page={viewing.page} title={viewing.label.replace(/ · p\.\d+$/, "")} query={viewing.snippet.split(" | ")[0]} exact={viewing.snippet} onClose={() => setViewing(null)} />}
    </div>
  );
}
