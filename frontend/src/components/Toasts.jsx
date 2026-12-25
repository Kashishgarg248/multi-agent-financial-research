import Icon from "./Icons.jsx";

export default function Toasts({ toasts, onClose }) {
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.type}`} role={t.type === "error" ? "alert" : "status"}>
          <Icon name={t.type === "error" ? "alert" : "check"} size={18} />
          <span>{t.text}</span>
          <button className="icon-btn" onClick={() => onClose(t.id)} aria-label="Dismiss"><Icon name="close" size={14} /></button>
        </div>
      ))}
    </div>
  );
}
