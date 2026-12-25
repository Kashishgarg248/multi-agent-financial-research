// Small line chart for one series. Handles 2 to 10 points and shows each value.
export default function TrendChart({ title, unit, points, note, source, onSource }) {
  if (!points || points.length < 2) return null;
  const W = 300, H = 150, px = 34, py = 28;
  const vals = points.map((p) => p.value);
  const min = Math.min(...vals), max = Math.max(...vals);
  const span = max - min || Math.abs(max) || 1;
  const x = (i) => px + (i * (W - 2 * px)) / (points.length - 1);
  const y = (v) => H - py - ((v - min) / span) * (H - 2 * py);
  const fmt = (v) => (unit === "%" ? `${v.toFixed(1)}%` : Math.abs(v) >= 100 ? Math.round(v).toLocaleString() : Number(v.toFixed(2)).toLocaleString());
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`).join(" ");
  const change = points[0].value ? ((points[points.length - 1].value - points[0].value) / Math.abs(points[0].value)) * 100 : null;
  const up = points[points.length - 1].value >= points[0].value;
  return (
    <figure className="trend">
      <figcaption><strong>{title}</strong><span className="muted small">{unit && unit !== "%" ? unit : ""}</span></figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${title} over ${points.length} periods`}>
        <path d={`${path} L${x(points.length - 1)} ${H - py} L${x(0)} ${H - py} Z`} className={up ? "area up" : "area down"} />
        <path d={path} className={up ? "line up" : "line down"} />
        {points.map((p, i) => (
          <g key={p.label}>
            <circle cx={x(i)} cy={y(p.value)} r="3.5" className={up ? "dot up" : "dot down"} />
            <text x={x(i)} y={y(p.value) - 8} textAnchor="middle" className="t-val">{fmt(p.value)}</text>
            <text x={x(i)} y={H - 8} textAnchor="middle" className="t-lbl">{p.label.replace("Previous year", "Prev.").replace("Latest year", "Latest")}</text>
          </g>
        ))}
      </svg>
      <div className="trend-foot">
        {change != null && <span className={up ? "up" : "down"}>{up ? "▲" : "▼"} {Math.abs(change).toFixed(1)}% over the period</span>}
        {note && <span className="muted small">{note}</span>}
        {source && <button className="link small" onClick={onSource}>{source}</button>}
      </div>
    </figure>
  );
}
