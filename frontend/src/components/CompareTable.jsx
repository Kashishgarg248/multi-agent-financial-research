import { useState } from "react";
import Icon from "./Icons.jsx";
import { CiteButton, Inline } from "./Rich.jsx";

const PALETTE = ["#2b5fd9", "#e8590c", "#2f9e44", "#9c36b5", "#e03131", "#0c8599"];
const CAT_TITLE = { profitability: "Profitability", growth: "Growth", leverage: "Leverage", structure: "Structure", cash: "Cash", risk: "Risk" };

function Scorecard({ sc, columns }) {
  if (!sc || !sc.ranking || sc.ranking.length < 2) return null;
  const col = Object.fromEntries(columns.map((c, i) => [c.document_id, { ...c, color: PALETTE[i % PALETTE.length] }]));
  const first = sc.ranking[0];
  return (
    <div className="scorecard">
      <div className="score-head">
        <h4>Scorecard</h4>
        <span className={sc.verdict === "clear" ? "chip ok" : "chip work"}>
          {sc.verdict === "clear" ? `${col[first].label} leads` : "Too close to call"}
        </span>
      </div>
      <ol className="score-rank">
        {sc.ranking.map((id, i) => (
          <li key={id}>
            <span className="rank-no">{i + 1}</span>
            <div className="grow">
              <div className="score-line"><b>{col[id].label}</b><span className="score-num">{sc.overall[id].toFixed(0)}<small>/100</small></span></div>
              <div className="bar"><span style={{ width: `${Math.max(sc.overall[id], 2)}%`, background: col[id].color }} /></div>
              <div className="cat-chips">
                {sc.categories.filter((c) => sc.scores[id] && sc.scores[id][c.id]).map((c) => {
                  const v = sc.scores[id][c.id];
                  return (
                    <span key={c.id} className={`cat ${c.leader_document_id === id ? "lead" : ""}`} title={`${v.rows_used} measure${v.rows_used === 1 ? "" : "s"}, ${v.wins} best, ${v.losses} weakest`}>
                      {CAT_TITLE[c.id] || c.title} {v.score.toFixed(0)}
                    </span>
                  );
                })}
              </div>
            </div>
          </li>
        ))}
      </ol>
      <p className="muted small">{sc.method}</p>
    </div>
  );
}

function SeriesChart({ block }) {
  const [tip, setTip] = useState(null);
  const W = 560, H = 220, P = { l: 44, r: 14, t: 12, b: 28 };
  const all = block.series.flatMap((s) => s.points.map((p) => p.index));
  const lo = Math.min(...all, 100) * 0.95, hi = Math.max(...all) * 1.05;
  const n = Math.max(...block.series.map((s) => s.points.length));
  const x = (i) => P.l + (i / (n - 1)) * (W - P.l - P.r);
  const y = (v) => P.t + (1 - (v - lo) / (hi - lo)) * (H - P.t - P.b);
  return (
    <div className="series">
      <h4>{block.title}</h4>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={block.title}>
        {[0, 0.25, 0.5, 0.75, 1].map((t) => { const v = lo + (hi - lo) * t; return <g key={t}><line x1={P.l} x2={W - P.r} y1={y(v)} y2={y(v)} className="grid" /><text x={P.l - 6} y={y(v) + 4} textAnchor="end" className="axis">{v.toFixed(0)}</text></g>; })}
        <line x1={P.l} x2={W - P.r} y1={y(100)} y2={y(100)} className="base" />
        {block.series.map((s, k) => (
          <g key={s.document_id}>
            <polyline fill="none" stroke={PALETTE[k % PALETTE.length]} strokeWidth="2.2" points={s.points.map((p, i) => `${x(i)},${y(p.index)}`).join(" ")} />
            {s.points.map((p, i) => <circle key={i} cx={x(i)} cy={y(p.index)} r="3.6" fill={PALETTE[k % PALETTE.length]} onMouseEnter={() => setTip({ s, p, i, k })} onMouseLeave={() => setTip(null)} />)}
          </g>
        ))}
        {block.series[0].points.map((p, i) => <text key={i} x={x(i)} y={H - 8} textAnchor="middle" className="axis">{p.label}</text>)}
      </svg>
      <div className="legend">{block.series.map((s, k) => <span key={s.document_id}><i style={{ background: PALETTE[k % PALETTE.length] }} />{s.label}</span>)}</div>
      <p className="muted small">{tip ? `${tip.s.label}, ${tip.p.label}: ${tip.p.value.toLocaleString()} ${tip.s.unit || ""} (index ${tip.p.index})` : "100 is the first year of each series, so growth is comparable between companies of different size. Hover a point for the figure."}{!block.aligned && " The series cover different years."}</p>
    </div>
  );
}

function toCsv(data) {
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const head = ["Section", "Measure", ...data.columns.map((c) => c.label), "Peer median"];
  const lines = [head];
  data.sections.forEach((sec) => sec.rows.forEach((r) => {
    const cells = Object.fromEntries(r.cells.map((c) => [c.document_id, c]));
    lines.push([sec.title, r.label, ...data.columns.map((c) => (cells[c.document_id] && cells[c.document_id].value != null ? cells[c.document_id].display + (cells[c.document_id].change ? ` (${cells[c.document_id].change})` : "") : "")), r.median_display || ""]);
  }));
  return lines.map((l) => l.map(esc).join(",")).join("\n");
}

function download(data) {
  const blob = new Blob([toCsv(data)], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "comparison.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// Side-by-side benchmarking produced by the Comparison Agent. Every cell cites its source row; best and weakest values are marked.
export default function CompareTable({ data, onCite, compact }) {
  const { columns, sections, insights, warnings, sources } = data;
  const showMedian = columns.length >= 3;
  return (
    <div className="compare">
      {warnings.length > 0 && <ul className="compare-warn">{warnings.map((w, i) => <li key={i}><span className="warn-dot">!</span>{w}</li>)}</ul>}
      {!compact && <Scorecard sc={data.scorecard} columns={columns} />}
      {!compact && insights.length > 0 && (
        <div className="insights">
          <h4>Key findings</h4>
          <ul>{insights.map((i) => <li key={i.key}><Inline text={i.text + i.source_ids.map((s) => ` [${s}]`).join("")} sources={sources} onCite={onCite} /></li>)}</ul>
        </div>
      )}
      {!compact && (data.series || []).map((b) => <SeriesChart key={b.metric} block={b} />)}
      <div className="table-wrap">
        <table className="cmp">
          <thead>
            <tr>
              <th>Measure</th>
              {columns.map((c) => <th key={c.document_id} className="num">{c.label}{c.unit ? <small> · {c.unit}</small> : null}{!compact && c.rows_total ? <small className={c.coverage_pct < 60 ? "cov low" : "cov"} title={`${c.rows_filled} of ${c.rows_total} measures found`}>{c.coverage_pct}% filled</small> : null}</th>)}
              {showMedian && <th className="num">Peer median</th>}
            </tr>
          </thead>
          {sections.map((sec) => (
            <tbody key={sec.id}>
              <tr className="cmp-sec"><td colSpan={columns.length + 1 + (showMedian ? 1 : 0)}>{sec.title}</td></tr>
              {sec.rows.map((r) => {
                const cells = Object.fromEntries(r.cells.map((c) => [c.document_id, c]));
                return (
                  <tr key={r.key}>
                    <td title={r.note || ""}>{r.label}{r.higher_is_better === false && <small className="muted"> (lower is better)</small>}{r.note && <small className="muted"> · {r.note}</small>}</td>
                    {columns.map((c) => {
                      const cell = cells[c.document_id];
                      const best = r.best_document_id === c.document_id, worst = r.worst_document_id === c.document_id;
                      const out = (r.outliers || []).includes(c.document_id);
                      return (
                        <td key={c.document_id} className={`num ${best ? "best" : ""} ${worst ? "worst" : ""} ${out ? "outlier" : ""}`}>
                          {cell && cell.value != null ? (
                            <>
                              {cell.display}{out && <span className="out-flag" title="Far from the peer median">⚑</span>}{cell.source_id && <CiteButton id={cell.source_id} sources={sources} onCite={onCite} />}
                              {cell.change && <small className={`mom ${cell.improved === true ? "good" : cell.improved === false ? "bad" : ""}`} title="Change from the previous year">{cell.trend === "up" ? "▲" : cell.trend === "down" ? "▼" : "●"} {cell.change}</small>}
                            </>
                          ) : <span className="muted" title={cell?.note || "Not found in this document"}>-</span>}
                        </td>
                      );
                    })}
                    {showMedian && <td className="num muted">{r.median_display || "-"}</td>}
                  </tr>
                );
              })}
            </tbody>
          ))}
        </table>
      </div>
      <div className="row-between">
        <p className="muted small grow">Green is the strongest value in a row and red the weakest; values within rounding distance are not ranked. ▲▼ show the change from the previous year (green when that is an improvement). Amounts are only ranked when the currency is the same; ratios always are.</p>
        {!compact && <button className="chip-btn" onClick={() => download(data)}><Icon name="download" size={14} /> CSV</button>}
      </div>
    </div>
  );
}
