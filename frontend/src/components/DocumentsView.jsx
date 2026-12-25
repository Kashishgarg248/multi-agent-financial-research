import { ANALYSIS_LABEL, STATUS_LABEL, analysing, colorFor, docName, fmtSeconds, initials, isBusy } from "../util.js";
import Icon from "./Icons.jsx";
import { DocGridSkeleton } from "./Skeleton.jsx";

function Chip({ d }) {
  if (d.status === "indexed" && d.analysis_status) {
    const a = d.analysis_status;
    return <span className={`chip ${a === "done" ? "ok" : a === "failed" ? "bad" : "work"}`}>{a === "done" ? "Indexed · Analyzed" : ANALYSIS_LABEL[a]}</span>;
  }
  const cls = d.status === "indexed" ? "ok" : d.status === "failed" ? "bad" : "work";
  return <span className={`chip ${cls}`}>{STATUS_LABEL[d.status] || d.status}{isBusy(d) ? ` ${d.progress}%` : ""}</span>;
}

function Card({ d, onOpen, onDelete }) {
  const name = d.company || d.filename;
  const open = () => onOpen(d);
  return (
    <article className="doc-card" role="button" tabIndex={0} onClick={open} onKeyDown={(e) => e.key === "Enter" && open()} aria-label={`Open details of ${docName(d)}`}>
      <header>
        <span className="avatar" style={{ background: colorFor(name) }}>{initials(name)}</span>
        <div className="grow"><strong>{name}</strong><small>{d.fiscal_year || "No year"}{d.is_seed && <span className="tag">seed</span>}</small></div>
        <Chip d={d} />
      </header>
      <p className="file" title={d.filename}>{d.filename}</p>
      {isBusy(d) ? (
        <div><div className="proc-detail">{analysing(d) ? d.analysis_detail : d.detail || "Working..."}</div><div className="bar"><div className="bar-fill shimmer" style={{ width: `${Math.max(d.progress, 3)}%` }} /></div></div>
      ) : d.status === "failed" ? (
        <p className="err-text">{d.error}</p>
      ) : (
        <dl className="mini">
          <div><dt>Pages</dt><dd>{d.pages}</dd></div>
          <div><dt>Figures</dt><dd>{d.metric_count || "-"}</dd></div>
          <div className={d.flag_high ? "flagged" : ""}><dt>Red flags</dt><dd>{d.analysis_status === "done" ? d.flag_count : "-"}</dd></div>
        </dl>
      )}
      <footer>
        <span className="muted small">{d.search_mode ? `${d.search_mode} search` : ""}</span>
        {!d.is_seed && !isBusy(d) && (
          <button className="icon-btn danger" onClick={(e) => { e.stopPropagation(); onDelete(d); }} aria-label={`Delete ${name}`} title="Delete"><Icon name="trash" size={16} /></button>
        )}
      </footer>
    </article>
  );
}

function Table({ docs, onOpen, onDelete }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Company</th><th>Year</th><th>File</th><th>Status</th><th className="num">Pages</th><th className="num">Figures</th><th className="num">Red flags</th><th>Search</th><th /></tr></thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id}>
              <td><button className="link" onClick={() => onOpen(d)}>{d.company || "-"}</button>{d.is_seed && <span className="tag">seed</span>}</td>
              <td>{d.fiscal_year || "-"}</td>
              <td className="file" title={d.filename}>{d.filename}</td>
              <td><Chip d={d} />{d.error && <div className="err-text">{d.error}</div>}</td>
              <td className="num">{d.pages || "-"}</td><td className="num">{d.metric_count || "-"}</td>
              <td className={`num ${d.flag_high ? "down" : ""}`}>{d.analysis_status === "done" ? d.flag_count : "-"}</td>
              <td>{d.search_mode || "-"}</td>
              <td>{!d.is_seed && !isBusy(d) && <button className="icon-btn danger" onClick={() => onDelete(d)} aria-label={`Delete ${d.company || d.filename}`} title="Delete"><Icon name="trash" size={16} /></button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function DocumentsView({ docs, loading, view, onView, onOpen, onDelete }) {
  return (
    <section className="docs-section">
      <div className="section-head">
        <h3>Documents <span className="count">{docs.length}</span></h3>
        <div className="view-toggle" role="group" aria-label="Layout">
          <button className={view === "cards" ? "on" : ""} onClick={() => onView("cards")} aria-label="Card view" title="Cards"><Icon name="grid" size={16} /></button>
          <button className={view === "table" ? "on" : ""} onClick={() => onView("table")} aria-label="Table view" title="Table"><Icon name="list" size={16} /></button>
        </div>
      </div>
      {loading && docs.length === 0 ? <DocGridSkeleton /> : docs.length === 0 ? (
        <div className="card empty">
          <Icon name="folder" size={34} /><h3>No documents yet</h3>
          <p className="muted">Upload a PDF above, or run <code>python -m scripts.ingest_seed</code> to load the seed reports.</p>
        </div>
      ) : view === "cards" ? (
        <div className="doc-grid">{docs.map((d) => <Card key={d.id} d={d} onOpen={onOpen} onDelete={onDelete} />)}</div>
      ) : (
        <div className="card"><Table docs={docs} onOpen={onOpen} onDelete={onDelete} /></div>
      )}
    </section>
  );
}
