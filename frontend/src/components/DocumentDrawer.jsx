import { STATUS_LABEL, colorFor, docName, fmtSeconds, initials, isBusy } from "../util.js";
import Icon from "./Icons.jsx";

const STAGES = [["validate", "Validate", "#7aa7e6"], ["parse", "Read pages", "#2b6fd6"], ["chunk", "Chunk", "#1d4478"], ["embed", "Embed", "#8e6fd6"], ["index", "Index", "#3aa776"]];

export default function DocumentDrawer({ doc, onClose, onSearch, onAsk, onEvaluate, onAnalyze, onDelete }) {
  const name = doc.company || doc.filename;
  const t = doc.timings || {};
  const total = t.total || 0;
  const ready = doc.status === "indexed";
  const facts = [["Pages", doc.pages], ["Chunks", doc.chunks], ["Words", (doc.words || 0).toLocaleString()],
    ["Table rows", doc.table_rows], ["Empty pages", doc.empty_pages], ["Search mode", doc.search_mode || "-"]];
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={`Details of ${docName(doc)}`}>
        <header>
          <span className="avatar big" style={{ background: colorFor(name) }}>{initials(name)}</span>
          <div className="grow"><h3>{name}</h3><p className="muted small">{doc.fiscal_year || "No fiscal year"} · {doc.filename}</p></div>
          <button className="icon-btn" onClick={onClose} aria-label="Close details"><Icon name="close" size={18} /></button>
        </header>
        <span className={`chip ${ready ? "ok" : doc.status === "failed" ? "bad" : "work"}`}>{STATUS_LABEL[doc.status] || doc.status}{isBusy(doc) ? ` ${doc.progress}%` : ""}</span>
        {doc.error && <p className="err-text">{doc.error}</p>}
        {isBusy(doc) && <p className="muted small">{doc.detail}</p>}

        <div className="facts">{facts.map(([k, v]) => <div key={k}><b>{v}</b><small>{k}</small></div>)}</div>

        <h4>Processing time {total ? `· ${fmtSeconds(total)}` : ""}</h4>
        {total ? (
          <>
            <div className="stack-bar tall">{STAGES.map(([k, , c]) => <i key={k} style={{ width: `${((t[k] || 0) / total) * 100}%`, background: c }} />)}</div>
            <ul className="timing-list">{STAGES.filter(([k]) => t[k] != null).map(([k, label, c]) => (
              <li key={k}><span><i style={{ background: c }} />{label}</span><b>{fmtSeconds(t[k])}</b></li>))}</ul>
          </>
        ) : <p className="muted small">Timings appear once processing finishes.</p>}

        {ready && (
          <div className="facts analysis-facts">
            <div><b>{["done", "partial"].includes(doc.analysis_status) ? doc.metric_count : "-"}</b><small>Figures found</small></div>
            <div className={doc.flag_high ? "flagged" : ""}><b>{doc.analysis_status === "done" ? doc.flag_count : "-"}</b><small>Red flags</small></div>
            <div><b>{doc.analysis_status === "done" ? "Done" : doc.analysis_status === "partial" ? "Partial" : doc.analysis_status || "-"}</b><small>Analysis</small></div>
          </div>
        )}

        <div className="drawer-actions">
          <button className="primary" disabled={!ready} onClick={() => onAnalyze(doc)}><Icon name="chart" size={16} /> Open analysis</button>
          <button disabled={!ready} onClick={() => onSearch(doc)}><Icon name="search" size={16} /> Search this document</button>
          <button disabled={!ready} onClick={() => onAsk(doc)}><Icon name="sparkles" size={16} /> Ask the assistant about it</button>
          <button disabled={!ready} onClick={() => onEvaluate(doc)}><Icon name="chart" size={16} /> Evaluate this document</button>
          {!doc.is_seed && !isBusy(doc) && <button className="danger-btn" onClick={() => onDelete(doc)}><Icon name="trash" size={16} /> Delete</button>}
        </div>
      </aside>
    </>
  );
}
