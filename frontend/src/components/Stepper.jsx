import Icon from "./Icons.jsx";

export default function Stepper({ steps }) {
  const current = steps.findIndex((s) => !s.done);
  return (
    <ol className="stepper" aria-label="Getting started">
      {steps.map((s, i) => (
        <li key={s.label} className={s.done ? "done" : i === current ? "current" : ""}>
          <span className="dot">{s.done ? <Icon name="check" size={13} /> : i + 1}</span>
          <span className="lbl">{s.label}</span>
        </li>
      ))}
    </ol>
  );
}
