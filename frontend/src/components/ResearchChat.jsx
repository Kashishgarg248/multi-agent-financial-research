import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api.js";
import { docName } from "../util.js";
import CompareTable from "./CompareTable.jsx";
import DocPicker from "./DocPicker.jsx";
import Icon, { Spinner } from "./Icons.jsx";
import PageModal from "./PageModal.jsx";
import { RichText, Verification } from "./Rich.jsx";

const INTENT = { metric: "Figures", ratio: "Ratio", compare: "Compare", flags: "Red flags", trend: "Trend", text: "Document text", overview: "Overview" };
const STAGES = ["Planning the question", "Looking up the extracted figures", "Searching the document text", "Checking every citation"];
const STARTERS = [
  "What is each company's revenue and net profit, and which one is more profitable?",
  "Compare debt to equity and current ratio, then list the main red flags for each",
  "Show the revenue trend and explain what changed in the latest year",
  "Is there an auditor qualification, going concern doubt or emphasis of matter?",
];
const plain = (t) => t.replace(/\[S\d+\]/g, "").replace(/\*\*|`/g, "");

const GUARD_LABEL = {
  injection: "Rules can't be changed", accusation: "Intent can't be shown", advice: "No investment advice", market: "Market data not in documents",
  forecast: "No forecasts", external: "Outside benchmark", unknown_entity: "Company not found", unselected: "Company not selected",
  missing_year: "Period not covered", period: "Annual figures only",
};
const guardLabel = (k) => (k.startsWith("premise_") ? "Premise corrected" : GUARD_LABEL[k] || k);

function GuardChips({ guards }) {
  if (!guards || guards.length === 0) return null;
  const seen = {};
  guards.forEach((g) => { const l = guardLabel(g.kind); if (!seen[l]) seen[l] = g; });
  return (
    <div className="guard-chips" aria-label="What the guard did">
      <Icon name="shield" size={14} />
      {Object.entries(seen).map(([label, g]) => <span key={label} className={g.severity === "refuse" ? "chip bad" : g.severity === "correct" ? "chip work" : "chip"} title={g.message}>{label}</span>)}
    </div>
  );
}

function Steps({ steps }) {
  return (
    <ol className="steps">
      {steps.map((s) => (
        <li key={s.id} className={s.status}>
          <div className="step-head">
            <span className="step-no">{s.id}</span>
            <span className="tag">{INTENT[s.intent] || s.intent}</span>
            <b>{s.question}</b>
            <span className={s.status === "answered" ? "chip ok" : s.status === "declined" ? "chip work" : "chip bad"}>{s.status === "answered" ? `${s.findings.length} finding${s.findings.length === 1 ? "" : "s"}` : s.status === "declined" ? "declined" : "not found"}</span>
          </div>
          {s.scope && s.scope.length > 0 && <p className="muted small">Documents: {s.scope.map((d) => d.label).join(", ")}</p>}
          <p className="small">{s.reasoning}</p>
          {s.guards && s.guards.length > 0 && <ul className="guard-notes">{s.guards.map((g, i) => <li key={i}><b>{guardLabel(g.kind)}:</b> {g.message}</li>)}</ul>}
        </li>
      ))}
    </ol>
  );
}

function Answer({ m, last, onCite, onAsk, onCopy }) {
  const r = m.result;
  const src = r.all_sources || r.sources || [];
  return (
    <div className="msg bot research">
      <div className="bubble">
        <GuardChips guards={r.guards} />
        <RichText text={m.text} sources={src} onCite={onCite} />
        {!r.found && !r.declined && <p className="muted small hint">Try wording from the report itself (for example “borrowings” or “profit for the year”), or select more documents.</p>}
      </div>
      <div className="msg-meta">
        <span className="mode-tag"><Icon name={r.mode === "research-ai" ? "sparkles" : "file"} size={13} /> {r.mode === "research-ai" ? "AI-written, checked against sources" : "Composed from extracted figures and document text"}</span>
        <Verification v={r.verification} />
        <span>{r.elapsed_s}s</span>
        <button className="link small" onClick={() => onCopy(m.text)}><Icon name="copy" size={13} /> Copy</button>
      </div>
      {r.ai_note && <p className="muted small note-line"><Icon name="info" size={13} /> {r.ai_note}</p>}
      {r.comparison && (
        <details className="more" open={r.comparison.sections.reduce((n, sec) => n + sec.rows.length, 0) <= 10}>
          <summary><Icon name="layers" size={14} /> Side-by-side comparison ({r.comparison.sections.reduce((n, sec) => n + sec.rows.length, 0)} measures)</summary>
          <CompareTable data={r.comparison} onCite={onCite} compact />
        </details>
      )}
      <details className="more">
        <summary><Icon name="zap" size={14} /> How this was worked out ({r.steps.length} step{r.steps.length === 1 ? "" : "s"}{r.planned_by === "ai" ? ", AI plan" : ""})</summary>
        <Steps steps={r.steps} />
      </details>
      {r.sources.length > 0 && (
        <details className="more">
          <summary><Icon name="file" size={14} /> Sources ({r.sources.length})</summary>
          <ul className="source-list">
            {r.sources.map((s) => (
              <li key={s.id}>
                <button className="cite" onClick={() => onCite(s)}>{s.id.slice(1)}</button>
                <div className="grow"><b>{s.label}</b><code>{s.snippet}</code></div>
                <button className="link small" onClick={() => onCite(s)}>View page</button>
              </li>
            ))}
          </ul>
        </details>
      )}
      {last && r.suggestions && r.suggestions.length > 0 && (
        <div className="chips">{r.suggestions.map((s) => <button key={s} className="chip-btn soft" onClick={() => onAsk(s)}>{s}</button>)}</div>
      )}
    </div>
  );
}

export default function ResearchChat({ sessionId, docs, preset, notify }) {
  const indexed = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const [selected, setSelected] = useState([]);
  const [messages, setMessages] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState(0);
  const [viewing, setViewing] = useState(null);
  const end = useRef(null);
  const field = useRef(null);

  useEffect(() => {      // keep the scope valid as documents finish indexing or are deleted; default to all of them
    setSelected((prev) => {
      const valid = prev.filter((id) => indexed.some((d) => d.id === id));
      return valid.length ? valid : indexed.map((d) => d.id);
    });
  }, [indexed]);
  useEffect(() => {
    if (!preset) return;
    if (preset.ids && preset.ids.length) setSelected(preset.ids);
    if (preset.text) { setInput(preset.text); if (field.current) field.current.focus(); }
  }, [preset]);

  useEffect(() => {      // the conversation belongs to the session and survives reloads
    let alive = true;
    setLoaded(false);
    api.researchHistory(sessionId)
      .then((h) => alive && (setMessages(h), setLoaded(true)))
      .catch(() => alive && setLoaded(true));
    return () => { alive = false; };
  }, [sessionId]);

  useEffect(() => { if (end.current) end.current.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages, busy]);
  useEffect(() => {
    if (!busy) return undefined;
    setStage(0);
    const t = setInterval(() => setStage((s) => Math.min(s + 1, STAGES.length - 1)), 1100);
    return () => clearInterval(t);
  }, [busy]);

  async function send(text = input) {
    const q = text.trim();
    if (!q || busy) return;
    if (!selected.length) return notify("error", "Choose at least one indexed document.");
    setMessages((m) => [...m, { role: "user", text: q }]);
    setInput("");
    setBusy(true);
    try {
      const r = await api.researchAsk(sessionId, q, selected);
      setMessages((m) => [...m, { role: "assistant", text: r.answer, result: r }]);
    } catch (err) {
      notify("error", err.message);
      setMessages((m) => m.slice(0, -1));
      setInput(q);
    } finally {
      setBusy(false);
    }
  }

  async function clear() {
    try {
      await api.researchClear(sessionId);
      setMessages([]);
    } catch (err) {
      notify("error", err.message);
    }
  }

  async function copy(text) {
    try { await navigator.clipboard.writeText(plain(text)); notify("success", "Answer copied."); } catch { notify("error", "Copy is not available in this browser."); }
  }

  const cite = (s) => setViewing(s);
  const lastBot = [...messages].map((m, i) => [m, i]).filter(([m]) => m.role === "assistant").map(([, i]) => i).pop();
  const pending = indexed.filter((d) => selected.includes(d.id) && d.analysis_status !== "done");

  if (indexed.length === 0) {
    return (
      <section className="card empty">
        <Icon name="sparkles" size={34} /><h3>Nothing to research yet</h3>
        <p className="muted">Upload a report in the Documents tab and wait until it shows Indexed.</p>
      </section>
    );
  }

  return (
    <div className="research">
      <section className="card research-head">
        <div className="row-between">
          <div>
            <h3>Research assistant</h3>
            <p className="muted small">Ask one or several questions at once. Each answer shows its steps and cites the page it came from. Nothing is answered from outside your documents.</p>
          </div>
          {messages.length > 0 && <button className="link small" onClick={clear}><Icon name="trash" size={14} /> Clear conversation</button>}
        </div>
        <DocPicker docs={indexed} selected={selected} onChange={setSelected} label="Answer using" />
        {pending.length > 0 && <p className="muted small"><Icon name="info" size={13} /> {pending.map(docName).join(", ")} {pending.length === 1 ? "is" : "are"} still being analysed, so figures from {pending.length === 1 ? "it" : "them"} may be missing for now.</p>}
      </section>

      <section className="chat-window" aria-live="polite">
        {!loaded && <p className="muted"><Spinner small /> Loading conversation...</p>}
        {loaded && messages.length === 0 && (
          <div className="chat-empty">
            <Icon name="sparkles" size={30} /><h3>Ask a financial question</h3>
            <p className="muted">Try a multi-part question. The agent splits it, answers each part, and shows the evidence.</p>
            <div className="chips center">{STARTERS.map((s) => <button key={s} className="chip-btn soft" onClick={() => send(s)}>{s}</button>)}</div>
          </div>
        )}
        {messages.map((m, i) => m.role === "user"
          ? <div key={i} className="msg user"><div className="bubble">{m.text}</div></div>
          : m.result
            ? <Answer key={i} m={m} last={i === lastBot && !busy} onCite={cite} onAsk={send} onCopy={copy} />
            : <div key={i} className="msg bot"><div className="bubble">{m.text}</div></div>)}
        {busy && <div className="msg bot"><div className="bubble typing"><Spinner small /> {STAGES[stage]}...</div></div>}
        <div ref={end} />
      </section>

      <form className="chat-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea ref={field} rows={2} value={input} onChange={(e) => setInput(e.target.value)} disabled={busy} aria-label="Your question"
          placeholder="Ask about revenue, margins, debt, red flags, trends... or compare companies"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <button className="primary" type="submit" disabled={busy || !input.trim()}><Icon name="send" size={16} /> Ask</button>
      </form>
      <p className="muted small chat-foot">Enter to send · Shift+Enter for a new line · click a numbered badge to open the cited page</p>

      {viewing && <PageModal docId={viewing.document_id} page={viewing.page} title={viewing.label.replace(/ · p\.\d+$/, "")} query={viewing.snippet.split(" | ")[0]} exact={viewing.snippet} onClose={() => setViewing(null)} />}
    </div>
  );
}
