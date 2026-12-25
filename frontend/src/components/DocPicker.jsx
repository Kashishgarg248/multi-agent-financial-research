import { docName } from "../util.js";

// Checkbox pills for choosing which indexed documents an action uses.
export default function DocPicker({ docs, selected, onChange, label = "Documents" }) {
  const toggle = (id) => onChange(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  return (
    <div>
      <span className="muted small">{label}</span>
      <div className="doc-picks">
        {docs.map((d) => (
          <label key={d.id} className={selected.includes(d.id) ? "pick on" : "pick"} title={d.analysis_status === "done" ? "" : d.analysis_status === "partial" ? "One analysis agent failed: figures or red flags may be missing" : "Analysis not finished: figures may be missing"}>
            <input type="checkbox" checked={selected.includes(d.id)} onChange={() => toggle(d.id)} />{docName(d)}
            {d.analysis_status !== "done" && <span className="tag">{d.analysis_status === "partial" ? "partial" : d.analysis_status === "failed" ? "no analysis" : "analysing"}</span>}
          </label>
        ))}
      </div>
    </div>
  );
}
