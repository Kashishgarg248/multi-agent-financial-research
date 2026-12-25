import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import CompareTable from "./CompareTable.jsx";
import DocPicker from "./DocPicker.jsx";
import Icon, { Spinner } from "./Icons.jsx";
import PageModal from "./PageModal.jsx";

export default function ComparePanel({ sessionId, docs, preset, notify, onResearch }) {
  const indexed = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const [selected, setSelected] = useState([]);
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);
  const [viewing, setViewing] = useState(null);
  const [auto, setAuto] = useState(null);                       // when the automatic benchmark was last refreshed

  useEffect(() => {        // the benchmark is built by the pipeline after every analysed upload: show it straight away
    let alive = true;
    if (!sessionId) return undefined;
    api.benchmark(sessionId).then((b) => {
      if (alive && b.available) { setData(b.result); setSelected(b.doc_ids); setAuto(b.updated_at); }
      if (alive && !b.available) { setData(null); setAuto(null); }
    }).catch(() => {});
    return () => { alive = false; };
  }, [sessionId, indexed.length]);

  useEffect(() => { setSelected((prev) => { const v = prev.filter((id) => indexed.some((d) => d.id === id)); return v.length ? v : indexed.slice(0, 3).map((d) => d.id); }); }, [indexed]);
  useEffect(() => { if (preset && preset.ids && preset.ids.length) setSelected(preset.ids); }, [preset]);

  async function run() {
    if (selected.length < 2) return notify("error", "Choose at least two documents to compare.");
    setBusy(true);
    try { setData(await api.compare(selected)); setAuto(null); } catch (err) { notify("error", err.message); } finally { setBusy(false); }
  }

  if (indexed.length < 2) {
    return (
      <section className="card empty">
        <Icon name="layers" size={34} /><h3>Upload at least two reports</h3>
        <p className="muted">Comparison lines up the figures the Extraction Agent found in each document. Upload a second report and wait until it shows Indexed.</p>
      </section>
    );
  }
  return (
    <div className="stack">
      <section className="card">
        <h3>Compare companies</h3>
        <p className="muted small">Side-by-side benchmarking of the extracted figures and ratios. Every cell shows its source page; the strongest value in each row is marked.{auto && <> The benchmark below was built automatically after the latest upload ({auto}); choose other companies and press Compare to change it.</>}</p>
        <DocPicker docs={indexed} selected={selected} onChange={setSelected} label="Documents to compare (2 to 6)" />
        <div className="row-flex" style={{ marginTop: 12 }}>
          <button className="primary" onClick={run} disabled={busy || selected.length < 2}>{busy ? <><Spinner small /> Comparing...</> : <><Icon name="layers" size={16} /> Compare {selected.length}</>}</button>
          {data && <button className="chip-btn" onClick={() => onResearch(selected, "Which company is stronger overall and why?")}><Icon name="sparkles" size={14} /> Ask the research assistant about this</button>}
        </div>
      </section>
      {data && <section className="card"><CompareTable data={data} onCite={setViewing} /></section>}
      {viewing && <PageModal docId={viewing.document_id} page={viewing.page} title={viewing.label.replace(/ · p\.\d+$/, "")} query={viewing.snippet.split(" | ")[0]} exact={viewing.snippet} onClose={() => setViewing(null)} />}
    </div>
  );
}
