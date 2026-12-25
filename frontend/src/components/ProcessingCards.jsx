import { useEffect, useState } from "react";
import { STAGES, analysing, fmtSeconds, isBusy, overallProgress, stageIndex } from "../util.js";
import { Spinner } from "./Icons.jsx";

function Card({ doc, now, fetchedAt }) {
  const elapsed = Math.round((doc.elapsed_s || 0) + Math.max(0, (now - fetchedAt) / 1000));
  const p = overallProgress(doc);
  const eta = p >= 10 && p < 100 ? Math.round((elapsed * (100 - p)) / p) : null;
  const current = stageIndex(doc);
  const phase = analysing(doc) ? "Analyzing" : "Parsing";
  const detail = analysing(doc) ? doc.analysis_detail : doc.detail;
  const name = `${doc.company || doc.filename} ${doc.fiscal_year || ""}`.trim();
  return (
    <div className="loading-card processing" role="status" aria-label={`Processing ${name}`}>
      <Spinner />
      <div className="grow">
        <div className="proc-head">
          <strong>{phase} {name}</strong>
          <b>{p}%</b>
        </div>
        <div className="proc-detail">{detail || "Working..."}</div>
        <div className="bar big"><div className="bar-fill shimmer" style={{ width: `${Math.max(p, 3)}%` }} /></div>
        <ol className="stages">
          {STAGES.map((s, i) => (
            <li key={s} className={i < current ? "done" : i === current ? "now" : ""}>{s}</li>
          ))}
        </ol>
        <div className="proc-foot">
          <span>Elapsed {fmtSeconds(elapsed)}</span>
          {eta != null && <span>about {fmtSeconds(eta)} left</span>}
          <span className="muted">You can keep using the app while this runs.</span>
        </div>
      </div>
    </div>
  );
}

export default function ProcessingCards({ docs, fetchedAt }) {
  const busy = docs.filter(isBusy);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!busy.length) return undefined;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [busy.length]);
  if (!busy.length) return null;
  return (
    <section className="stack-tight">
      {busy.map((d) => <Card key={d.id} doc={d} now={now} fetchedAt={fetchedAt} />)}
    </section>
  );
}
