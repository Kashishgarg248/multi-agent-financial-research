import { fmtSeconds } from "../util.js";
import Icon, { Spinner } from "./Icons.jsx";

const NODES = [
  ["document", "Document Agent", "Reads, chunks and indexes the PDF"],
  ["extraction", "Extraction Agent", "Finds key figures with their source rows"],
  ["red_flag", "Red Flag Agent", "Checks ratios and text for risks"],
];

function summaryText(agent, s) {
  if (!s) return "";
  if (agent === "document") return `${s.pages} pages · ${s.chunks} chunks`;
  if (agent === "extraction") return `${s.core_found}/${s.core_total} core figures · ${s.ratios} ratios${s.trend_series ? ` · ${s.trend_series} multi-year trend${s.trend_series === 1 ? "" : "s"}` : ""}`;
  return `${s.flags} flag${s.flags === 1 ? "" : "s"}${s.high ? ` (${s.high} high)` : ""}`;
}

export default function PipelineView({ runs, analysisStatus, detail }) {
  const by = Object.fromEntries(runs.map((r) => [r.agent, r]));
  const running = ["pending", "running"].includes(analysisStatus);
  return (
    <div className="pipeline" aria-label="Agent pipeline">
      {NODES.map(([key, name, role], i) => {
        const r = by[key];
        const state = r ? r.status : running ? (key === "extraction" && /extract/i.test(detail || "") ? "running" : key === "red_flag" && /red flag/i.test(detail || "") ? "running" : "waiting") : "waiting";
        return (
          <div className="pipe-wrap" key={key}>
            {i > 0 && <span className="pipe-arrow" aria-hidden="true">→</span>}
            <div className={`pipe-node ${state}`} data-agent={key}>
              <div className="pipe-top">
                <span className="pipe-icon">{state === "running" ? <Spinner small /> : state === "done" ? <Icon name="check" size={14} /> : state === "failed" || state === "skipped" ? <Icon name="alert" size={14} /> : <Icon name="clock" size={14} />}</span>
                <strong>{name}</strong>
              </div>
              <p className="muted small">{role}</p>
              <div className="pipe-meta">
                <span className={`chip ${state === "done" ? "ok" : state === "failed" ? "bad" : "work"}`}>{state === "done" ? "Done" : state === "failed" ? "Failed" : state === "skipped" ? "Skipped" : state === "running" ? "Running" : "Waiting"}</span>
                {r && r.duration_s != null && <span className="muted small">{fmtSeconds(r.duration_s)}</span>}
                {r && r.attempts > 1 && <span className="tag" title="The agent failed once and was retried automatically">{r.attempts} attempts</span>}
              </div>
              {r && r.summary && <p className="pipe-sum">{summaryText(key, r.summary)}</p>}
              {r && r.error && <p className="err-text">{r.error}</p>}
            </div>
          </div>
        );
      })}
    </div>
  );
}
