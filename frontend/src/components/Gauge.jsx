import { scoreClass } from "../util.js";

export default function Gauge({ value, label, hint }) {
  const r = 34;
  const c = 2 * Math.PI * r;
  const pct = Math.max(0, Math.min(100, value || 0));
  return (
    <div className={`gauge ${scoreClass(pct)}`} title={hint}>
      <div className="ring">
        <svg viewBox="0 0 84 84" width="84" height="84" aria-hidden="true">
          <circle className="g-bg" cx="42" cy="42" r={r} />
          <circle className="g-fg" cx="42" cy="42" r={r} strokeDasharray={`${(c * pct) / 100} ${c}`} transform="rotate(-90 42 42)" />
        </svg>
        <b>{Math.round(pct)}%</b>
      </div>
      <small>{label}</small>
    </div>
  );
}
