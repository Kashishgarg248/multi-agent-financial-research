import { termRegExp } from "../util.js";

const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// Wraps matches in <mark>. `exact` (a string or list of strings) marks those exact lines; otherwise the words of `query`.
export default function Highlight({ text, query, exact }) {
  const lines = (Array.isArray(exact) ? exact : exact ? [exact] : []).filter((x) => x && text.includes(x));
  const re = lines.length ? new RegExp(`(${lines.map(escape).join("|")})`, "g") : termRegExp(query || "");
  if (!re) return <>{text}</>;
  return <>{text.split(re).map((part, i) => (i % 2 === 1 ? <mark key={i}>{part}</mark> : part))}</>;
}
