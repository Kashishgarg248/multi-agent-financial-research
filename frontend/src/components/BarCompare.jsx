import { colorFor } from "../util.js";

// Grouped bars: latest year vs previous year for a few figures (all in the same unit).
export default function BarCompare({ items, unit }) {
  if (!items.length) return null;
  const max = Math.max(...items.flatMap((i) => [Math.abs(i.current), Math.abs(i.previous ?? 0)])) || 1;
  const W = 520, rowH = 44, pad = 140;
  const w = (v) => Math.max(2, (Math.abs(v) / max) * (W - pad - 70));
  return (
    <svg viewBox={`0 0 ${W} ${items.length * rowH + 26}`} width="100%" role="img" aria-label="Latest year versus previous year" className="barcompare">
      {items.map((it, i) => (
        <g key={it.label} transform={`translate(0 ${i * rowH + 6})`}>
          <text x="0" y="17" className="bc-label">{it.label}</text>
          <rect x={pad} y="2" height="14" rx="4" width={w(it.current)} fill={colorFor("cur")} />
          <text x={pad + w(it.current) + 6} y="13" className="bc-val">{it.current.toLocaleString()}</text>
          {it.previous != null && (<>
            <rect x={pad} y="21" height="12" rx="4" width={w(it.previous)} fill="var(--line)" />
            <text x={pad + w(it.previous) + 6} y="31" className="bc-val muted">{it.previous.toLocaleString()}</text>
          </>)}
        </g>
      ))}
      <g transform={`translate(${pad} ${items.length * rowH + 14})`} className="bc-legend">
        <rect width="10" height="10" rx="3" fill={colorFor("cur")} /><text x="16" y="9">Latest year</text>
        <rect x="100" width="10" height="10" rx="3" fill="var(--line)" /><text x="116" y="9">Previous year{unit ? ` · ${unit}` : ""}</text>
      </g>
    </svg>
  );
}
