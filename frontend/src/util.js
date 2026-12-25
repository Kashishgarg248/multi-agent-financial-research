export const analysing = (d) => d.status === "indexed" && ["pending", "running"].includes(d.analysis_status);
export const isBusy = (d) => !["indexed", "failed"].includes(d.status) || analysing(d);

export function fmtSeconds(s) {
  if (s == null) return "-";
  if (s < 60) return `${s < 10 ? Number(s).toFixed(1) : Math.round(s)}s`;
  return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
}

export function fmtSize(bytes) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export const STAGES = ["Validate", "Read pages", "Chunk", "Index", "Extract figures", "Red flags"];
const STAGE_INDEX = { uploaded: -1, validating: 0, parsing: 1, chunking: 2, embedding: 3, indexing: 3, indexed: 4 };
export function stageIndex(d) {
  if (analysing(d)) return /red flag/i.test(d.analysis_detail || "") ? 5 : /extract/i.test(d.analysis_detail || "") ? 4 : 4;
  return STAGE_INDEX[d.status] ?? -1;
}
// One progress number across ingestion (0-70%) and analysis (70-100%).
export function overallProgress(d) {
  if (d.status !== "indexed") return Math.round((d.progress || 0) * 0.7);
  if (!analysing(d)) return 100;
  return /red flag/i.test(d.analysis_detail || "") ? 90 : /extract/i.test(d.analysis_detail || "") ? 80 : 72;
}

export const ANALYSIS_LABEL = { pending: "Queued for analysis", running: "Analyzing", done: "Analyzed", partial: "Partly analyzed", failed: "Analysis failed" };
export const STATUS_LABEL = {
  uploaded: "Queued", validating: "Validating", parsing: "Reading pages", chunking: "Chunking",
  embedding: "Embedding", indexing: "Indexing", indexed: "Indexed", failed: "Failed",
};

const escapeRegExp = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
export const queryTerms = (q) => [...new Set(q.toLowerCase().match(/[a-z0-9]{3,}/g) || [])];
export const termRegExp = (q) => {
  const terms = queryTerms(q);
  return terms.length ? new RegExp(`(${terms.map(escapeRegExp).join("|")})`, "gi") : null;
};

export const initials = (name) => (name || "?").split(/\s+/).filter(Boolean).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
const PALETTE = ["#2b6fd6", "#7c4dff", "#0f9d8a", "#d9822b", "#c2417a", "#4b7bec", "#3aa776", "#b5651d"];
export const colorFor = (name) => {
  let h = 0;
  for (const c of name || "") h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
};
export const scoreClass = (v, good = 90, ok = 70) => (v >= good ? "good" : v >= ok ? "ok" : "bad");
export const docName = (d) => `${d.company || d.filename} ${d.fiscal_year || ""}`.trim();
export function store(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v == null ? fallback : JSON.parse(v);
  } catch {
    return fallback;
  }
}
export function save(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage unavailable */ }
}
