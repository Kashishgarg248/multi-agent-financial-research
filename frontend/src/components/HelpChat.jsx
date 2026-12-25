import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { docName } from "../util.js";
import Icon from "./Icons.jsx";
import PageModal from "./PageModal.jsx";

const MODE_LABEL = {
  "docs-ai": ["sparkles", "AI answer from your documents"], "docs-extract": ["file", "Exact lines from your documents"],
  guide: ["help", "App guide"], analysis: ["chart", "Extracted figures and checks"], live: ["zap", "Live status"], "ai-help": ["sparkles", "AI help"],
};

// Minimal formatting: **bold**, `code`, [S1] citation buttons, and "- " bullet lists. No raw HTML is ever injected.
function Inline({ text, sources, onCite }) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[S\d+\])/g).map((p, i) => {
    if (p.startsWith("**")) return <strong key={i}>{p.slice(2, -2)}</strong>;
    if (p.startsWith("`")) return <code key={i}>{p.slice(1, -1)}</code>;
    if (/^\[S\d+\]$/.test(p)) {
      const id = p.slice(1, -1);
      const src = (sources || []).find((s) => s.id === id);
      return src ? <button key={i} className="cite" onClick={() => onCite(src)} title={`${src.label}: ${src.snippet}`}>{id.slice(1)}</button> : null;
    }
    return p;
  });
}

function RichText({ text, sources, onCite }) {
  const blocks = [];
  let list = [];
  const flush = () => { if (list.length) { blocks.push(<ul key={`u${blocks.length}`}>{list}</ul>); list = []; } };
  text.split("\n").forEach((line, i) => {
    if (line.startsWith("- ")) list.push(<li key={i}><Inline text={line.slice(2)} sources={sources} onCite={onCite} /></li>);
    else { flush(); if (line.trim()) blocks.push(<p key={`p${i}`}><Inline text={line} sources={sources} onCite={onCite} /></p>); }
  });
  flush();
  return <>{blocks}</>;
}

const plain = (t) => t.replace(/\[S\d+\]/g, "").replace(/\*\*|`/g, "");

export default function HelpChat({ sessionId, tab, docs, mode, seed, onNavigate, notify }) {
  const indexed = docs.filter((d) => d.status === "indexed");
  const greeting = () => ({
    from: "bot", mode: "guide", sources: [], greeting: true,
    text: mode === "ai"
      ? "Hi! Ask me anything about your documents (I answer with page references) or about using the app."
      : "Hi! Ask me about using the app, or ask a question about your documents and I'll show the exact lines with page references.",
    chips: ["How do I get started?", ...(indexed.length ? ["Summarize page 1", "What is the status of my documents?"] : ["What do the statuses mean?"]), "Can I ask questions about my documents?"],
  });
  const [open, setOpen] = useState(false);
  const [wide, setWide] = useState(false);
  const [messages, setMessages] = useState(() => [greeting()]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [scope, setScope] = useState([]);          // [] = all indexed documents
  const [scopeOpen, setScopeOpen] = useState(false);
  const [viewing, setViewing] = useState(null);
  const end = useRef(null);
  const field = useRef(null);

  useEffect(() => {
    if (end.current && end.current.scrollIntoView) end.current.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, busy, open]);
  useEffect(() => { if (open && field.current) field.current.focus(); }, [open]);
  useEffect(() => { setScope((s) => s.filter((id) => indexed.some((d) => d.id === id))); }, [docs]); // eslint-disable-line react-hooks/exhaustive-deps

  async function send(text, ids) {
    const msg = (text ?? input).trim();
    if (!msg || busy) return;
    const history = messages.filter((m) => !m.greeting).slice(-6).map((m) => ({ role: m.from === "user" ? "user" : "bot", text: m.text }));
    setInput("");
    setMessages((m) => [...m, { from: "user", text: msg }]);
    setBusy(true);
    try {
      const r = await api.helpChat(msg, sessionId, tab, history, ids ?? scope);
      setMessages((m) => [...m, { from: "bot", text: r.answer, chips: r.suggestions, action: r.action, sources: r.sources || [], mode: r.mode }]);
    } catch (e) {
      setMessages((m) => [...m, { from: "bot", text: e.message, chips: [], sources: [], mode: "guide" }]);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {   // another part of the app asked a question ("Ask the assistant about it")
    if (!seed) return;
    setOpen(true);
    if (seed.docIds) setScope(seed.docIds);
    if (seed.text) send(seed.text, seed.docIds || []);
  }, [seed]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onKey = (e) => {
      const tag = (e.target.tagName || "").toLowerCase();
      if (e.key === "?" && tag !== "input" && tag !== "textarea") { e.preventDefault(); setOpen(true); }
      if (e.key === "Escape" && open && !viewing) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, viewing]);

  async function copy(text) {
    try { await navigator.clipboard.writeText(plain(text)); notify("success", "Answer copied."); } catch { notify("error", "Copy is not available in this browser."); }
  }

  const lastBot = messages.map((m, i) => ({ m, i })).filter((x) => x.m.from === "bot").pop();
  const scopeLabel = scope.length === 0 ? "All documents" : scope.length === 1 ? docName(indexed.find((d) => d.id === scope[0]) || { filename: "1 document" }) : `${scope.length} documents`;
  const openSource = (s) => setViewing({ docId: s.document_id, page: s.page, title: `${s.company || "Document"} ${s.fiscal_year || ""}`.trim() });

  return (
    <>
      {!open && (
        <button className="help-launcher" onClick={() => setOpen(true)} aria-label="Open the assistant" title="Press ? to open">
          <Icon name="sparkles" size={20} /><span>Ask</span>
        </button>
      )}
      {open && (
        <section className={`help-panel ${wide ? "wide" : ""}`} role="dialog" aria-label="Assistant">
          <header>
            <div className="who"><span className="bot-avatar"><Icon name="sparkles" size={18} /></span>
              <div><strong>Workspace assistant</strong>
                <small className={`mode-pill ${mode === "ai" ? "ai" : ""}`} title={mode === "ai" ? "Written answers from Gemini, only from your documents, fact-checked" : "No AI key set: answers show exact lines from your documents. See Help > AI mode."}>
                  {mode === "ai" ? "AI mode" : "Offline mode"}</small></div></div>
            <div className="head-actions">
              <button className="icon-btn light" onClick={() => setMessages([greeting()])} title="Start a new chat">New</button>
              <button className="icon-btn light" onClick={() => setWide(!wide)} aria-label={wide ? "Shrink" : "Expand"}><Icon name={wide ? "minimize" : "maximize"} size={16} /></button>
              <button className="icon-btn light" onClick={() => setOpen(false)} aria-label="Close assistant"><Icon name="close" size={18} /></button>
            </div>
          </header>

          {indexed.length > 0 && (
            <div className="scope">
              <button className="scope-btn" onClick={() => setScopeOpen(!scopeOpen)} aria-expanded={scopeOpen}>
                <Icon name="file" size={14} /> Ask about: <strong>{scopeLabel}</strong> <Icon name="chevron" size={14} />
              </button>
              {scopeOpen && (
                <div className="scope-menu">
                  <label><input type="checkbox" checked={scope.length === 0} onChange={() => setScope([])} /> All documents</label>
                  {indexed.map((d) => (
                    <label key={d.id}><input type="checkbox" checked={scope.includes(d.id)} onChange={() => setScope((s) => (s.includes(d.id) ? s.filter((x) => x !== d.id) : [...s, d.id]))} /> {docName(d)}</label>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="help-body">
            {messages.map((m, i) => (
              <div key={i} className={`msg ${m.from}`}>
                <div className="bubble"><RichText text={m.text} sources={m.sources} onCite={openSource} /></div>
                {m.from === "bot" && (
                  <div className="msg-meta">
                    {m.mode && MODE_LABEL[m.mode] && <span className="mode-tag"><Icon name={MODE_LABEL[m.mode][0]} size={12} /> {MODE_LABEL[m.mode][1]}</span>}
                    {i > 0 && <button className="link tiny" onClick={() => copy(m.text)}><Icon name="copy" size={12} /> Copy</button>}
                  </div>
                )}
                {m.from === "bot" && m.sources && m.sources.length > 0 && (
                  <div className="sources"><span className="muted small">Sources:</span>
                    {m.sources.map((s) => <button key={s.id} className="src-chip" onClick={() => openSource(s)} title={s.snippet}><b>{s.id.slice(1)}</b> {s.label}</button>)}
                  </div>
                )}
                {m.from === "bot" && lastBot && lastBot.i === i && (
                  <>
                    {m.action && <button className="chip-btn action" onClick={() => { onNavigate(m.action.tab); setOpen(false); }}>{m.action.label} →</button>}
                    <div className="chips">{(m.chips || []).map((c) => <button key={c} className="chip-btn" onClick={() => send(c)}>{c}</button>)}</div>
                  </>
                )}
              </div>
            ))}
            {busy && <div className="msg bot"><div className="bubble typing"><i /><i /><i /></div></div>}
            <div ref={end} />
          </div>
          <form className="help-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
            <input ref={field} value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask about the app or your documents..." aria-label="Ask the assistant" />
            <button className="primary" type="submit" disabled={busy || !input.trim()} aria-label="Send"><Icon name="send" size={16} /></button>
          </form>
        </section>
      )}
      {viewing && <PageModal docId={viewing.docId} page={viewing.page} title={viewing.title} query="" onClose={() => setViewing(null)} />}
    </>
  );
}
