import Icon from "./Icons.jsx";

// Minimal formatting: **bold**, `code`, [S1] citation buttons and "- " bullet lists. No raw HTML is ever injected.
export function Inline({ text, sources, onCite }) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[S\d+\])/g).map((p, i) => {
    if (p.startsWith("**")) return <strong key={i}>{p.slice(2, -2)}</strong>;
    if (p.startsWith("`")) return <code key={i}>{p.slice(1, -1)}</code>;
    if (/^\[S\d+\]$/.test(p)) {
      const id = p.slice(1, -1);
      const src = (sources || []).find((s) => s.id === id);
      return src ? <button key={i} className="cite" onClick={() => onCite(src)} title={`${src.label}: ${src.snippet}`}>{id.slice(1)}</button> : null;
    }
    return p;
  });
}

export function RichText({ text, sources, onCite }) {
  const blocks = [];
  let list = [];
  const flush = () => { if (list.length) { blocks.push(<ul key={`u${blocks.length}`}>{list}</ul>); list = []; } };
  text.split("\n").forEach((line, i) => {
    if (line.startsWith("- ")) list.push(<li key={i}><Inline text={line.slice(2)} sources={sources} onCite={onCite} /></li>);
    else { flush(); if (line.trim()) blocks.push(<p key={`p${i}`}><Inline text={line} sources={sources} onCite={onCite} /></p>); }
  });
  flush();
  return <>{blocks}</>;
}

// One citation button for table cells. `source` comes from the same `sources` list the answer carries.
export function CiteButton({ id, sources, onCite }) {
  const src = (sources || []).find((s) => s.id === id);
  if (!src) return null;
  return <button className="cite" onClick={() => onCite(src)} title={`${src.label}: ${src.snippet}`}>{id.slice(1)}</button>;
}

export function Verification({ v }) {
  if (!v) return null;
  const bits = [];
  if (v.sentences) bits.push(`${v.cited_sentences}/${v.sentences} sentences cited`);
  if (v.numbers_checked) bits.push(`${v.numbers_supported}/${v.numbers_checked} numbers found in the cited text`);
  if (v.source_checks) bits.push(`${v.source_checks_ok}/${v.source_checks} figures match their source row`);
  if (v.table_rows) bits.push(`${v.table_rows_cited}/${v.table_rows} table rows cited`);
  return (
    <span className={v.passed ? "verify ok" : "verify bad"} title={v.passed ? "Every sentence has a valid citation and every number appears in its source." : (v.issues || []).join("\n")}>
      <Icon name={v.passed ? "check" : "alert"} size={13} /> {v.passed ? "Grounded" : "Check sources"}{bits.length ? ` · ${bits.join(" · ")}` : ""}
    </span>
  );
}
