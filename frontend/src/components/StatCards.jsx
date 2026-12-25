import Icon from "./Icons.jsx";

export default function StatCards({ docs }) {
  const indexed = docs.filter((d) => d.status === "indexed");
  const cards = [
    ["folder", "Documents", docs.length],
    ["check", "Indexed", indexed.length],
    ["file", "Pages", indexed.reduce((n, d) => n + d.pages, 0).toLocaleString()],
    ["layers", "Chunks", indexed.reduce((n, d) => n + d.chunks, 0).toLocaleString()],
  ];
  return (
    <div className="stats">
      {cards.map(([icon, label, value]) => (
        <div className="stat" key={label}>
          <span className="stat-icon"><Icon name={icon} size={18} /></span>
          <div><b>{value}</b><small>{label}</small></div>
        </div>
      ))}
    </div>
  );
}
