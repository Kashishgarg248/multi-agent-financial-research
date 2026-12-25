import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api.js";
import { docName, save, scoreClass, store } from "../util.js";
import Highlight from "./Highlight.jsx";
import Icon, { Spinner } from "./Icons.jsx";
import PageModal from "./PageModal.jsx";

const EXAMPLES = ["total revenue from operations", "profit for the year", "borrowings", "cash flow from operating activities",
  "contingent liabilities", "independent auditor's report", "dividend", "related party transactions"];

export default function SearchPanel({ docs, preset, notify, onSearched, onAsk }) {
  const indexed = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const [selected, setSelected] = useState([]);
  const [query, setQuery] = useState("");
  const [ran, setRan] = useState("");
  const [topK, setTopK] = useState(5);
  const [results, setResults] = useState(null);
  const [filter, setFilter] = useState("all");
  const [busy, setBusy] = useState(false);
  const [viewing, setViewing] = useState(null);
  const [recent, setRecent] = useState(() => store("recent_searches", []));
  const input = useRef(null);

  useEffect(() => {   // keep the selection valid as documents finish indexing or are deleted
    setSelected((prev) => {
      const valid = prev.filter((id) => indexed.some((d) => d.id === id));
      return valid.length ? valid : indexed.slice(0, 1).map((d) => d.id);
    });
  }, [indexed]);
  useEffect(() => { if (preset && preset.ids && preset.ids.length) setSelected(preset.ids); }, [preset]);

  useEffect(() => {   // "/" jumps to the search box
    const onKey = (e) => {
      const tag = (e.target.tagName || "").toLowerCase();
      if (e.key === "/" && tag !== "input" && tag !== "textarea" && input.current) { e.preventDefault(); input.current.focus(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const toggle = (id) => setSelected((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));

  async function run(q = query) {
    const text = q.trim();
    if (!text) return notify("error", "Type something to search for.");
    if (!selected.length) return notify("error", "Choose at least one indexed document.");
    setBusy(true);
    try {
      setResults(await api.search(text, selected, topK));
      setRan(text);
      setFilter("all");
      const next = [text, ...recent.filter((r) => r !== text)].slice(0, 6);
      setRecent(next);
      save("recent_searches", next);
      onSearched();
    } catch (err) {
      notify("error", err.message);
    } finally {
      setBusy(false);
    }
  }

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      notify("success", "Copied to clipboard.");
    } catch {
      notify("error", "Copy is not available in this browser.");
    }
  }

  if (indexed.length === 0) {
    return (
      <section className="card empty">
        <Icon name="search" size={34} /><h3>Nothing to search yet</h3>
        <p className="muted">Upload a PDF in the Documents tab and wait until it shows Indexed.</p>
      </section>
    );
  }

  const companies = results ? [...new Set(results.map((r) => `${r.company || "Document"} ${r.fiscal_year || ""}`.trim()))] : [];
  const shown = results ? results.filter((r) => filter === "all" || `${r.company || "Document"} ${r.fiscal_year || ""}`.trim() === filter) : [];

  return (
    <div className="stack">
      <section className="card">
        <h3>Search your documents</h3>
        <p className="muted small">Finds the pages that best match your words. Everything built later (metrics, red flags, answers, citations) depends on this. Press <kbd>/</kbd> to jump here.</p>
        <form onSubmit={(e) => { e.preventDefault(); run(); }} className="search-form">
          <div className="doc-picks">
            {indexed.map((d) => (
              <label key={d.id} className={selected.includes(d.id) ? "pick on" : "pick"}>
                <input type="checkbox" checked={selected.includes(d.id)} onChange={() => toggle(d.id)} />{docName(d)}
              </label>
            ))}
          </div>
          <div className="searchbar">
            <Icon name="search" size={18} />
            <input ref={input} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search, e.g. total revenue from operations" aria-label="Search query" />
            <select value={topK} onChange={(e) => setTopK(Number(e.target.value))} aria-label="Number of results">
              {[3, 5, 8, 10].map((n) => <option key={n} value={n}>{n} results</option>)}
            </select>
            <button className="primary" type="submit" disabled={busy}>{busy ? <><Spinner small /> Searching...</> : "Search"}</button>
          </div>
        </form>
        <div className="suggest">
          <span className="muted small">Try:</span>
          {EXAMPLES.slice(0, 6).map((e) => <button key={e} className="chip-btn" onClick={() => { setQuery(e); run(e); }}>{e}</button>)}
        </div>
        {recent.length > 0 && (
          <div className="suggest">
            <span className="muted small">Recent:</span>
            {recent.map((e) => <button key={e} className="chip-btn soft" onClick={() => { setQuery(e); run(e); }}>{e}</button>)}
            <button className="link small" onClick={() => { setRecent([]); save("recent_searches", []); }}>Clear</button>
          </div>
        )}
      </section>

      {results && results.length === 0 && (
        <section className="card empty"><Icon name="search" size={30} /><h3>No matching passages</h3><p className="muted">Try words that are printed in the report, or fewer words.</p></section>
      )}

      {results && results.length > 0 && (
        <div className="result-head">
          <span className="muted small">{results.length} passage{results.length === 1 ? "" : "s"} for “{ran}”</span>
          {companies.length > 1 && (
            <div className="filters">
              {["all", ...companies].map((c) => <button key={c} className={filter === c ? "pill on" : "pill"} onClick={() => setFilter(c)}>{c === "all" ? "All" : c}</button>)}
            </div>
          )}
        </div>
      )}

      {shown.map((r, i) => {
        const pct = Math.round(r.score * 100);
        const label = `${r.company || "Document"} ${r.fiscal_year || ""}`.trim();
        return (
          <article className="card result" key={r.chunk_id}>
            <header>
              <div>
                <span className="rank">#{i + 1}</span><strong>{label}</strong>
                <span className="page-badge">page {r.page}</span>
                {r.section && <span className="muted small"> · {r.section}</span>}
              </div>
              <div className={`score ${scoreClass(pct, 80, 50)}`} title={`Relative relevance ${pct}%`}>
                <div className="bar"><div className="bar-fill" style={{ width: `${pct}%` }} /></div><small>{pct}%</small>
              </div>
            </header>
            <pre className="snippet"><Highlight text={r.text.length > 700 ? r.text.slice(0, 700) + " ..." : r.text} query={ran} /></pre>
            <div className="result-actions">
              <button className="link" onClick={() => setViewing({ docId: r.document_id, page: r.page, title: label })}><Icon name="eye" size={15} /> View full page</button>
              <button className="link" onClick={() => copy(r.text)}><Icon name="copy" size={15} /> Copy text</button>
              <button className="link" onClick={() => onAsk({ text: `Summarize page ${r.page}`, docIds: [r.document_id] })}><Icon name="sparkles" size={15} /> Ask the assistant</button>
            </div>
          </article>
        );
      })}

      {viewing && <PageModal docId={viewing.docId} page={viewing.page} title={viewing.title} query={ran} onClose={() => setViewing(null)} />}
    </div>
  );
}
