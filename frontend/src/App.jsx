import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import AnalysisPanel from "./components/AnalysisPanel.jsx";
import DocumentDrawer from "./components/DocumentDrawer.jsx";
import DocumentsView from "./components/DocumentsView.jsx";
import EvaluationPanel from "./components/EvaluationPanel.jsx";
import HelpChat from "./components/HelpChat.jsx";
import Icon from "./components/Icons.jsx";
import ComparePanel from "./components/ComparePanel.jsx";
import ProcessingCards from "./components/ProcessingCards.jsx";
import ReportPanel from "./components/ReportPanel.jsx";
import ResearchChat from "./components/ResearchChat.jsx";
import SearchPanel from "./components/SearchPanel.jsx";
import { Skeleton } from "./components/Skeleton.jsx";
import StatCards from "./components/StatCards.jsx";
import Stepper from "./components/Stepper.jsx";
import Toasts from "./components/Toasts.jsx";
import UploadZone from "./components/UploadZone.jsx";
import { isBusy, save, store } from "./util.js";

const TITLE = "Financial Research Workspace";
const TABS = [["documents", "Documents", "file"], ["analysis", "Analysis", "zap"], ["search", "Search", "search"], ["research", "Research", "sparkles"], ["compare", "Compare", "layers"], ["report", "Report", "file"], ["evaluation", "Evaluation", "chart"]];
const FEATURES = [
  ["upload", "Upload and parse", "Drop an annual report. The Document Agent reads it page by page and shows live progress."],
  ["zap", "Figures and red flags", "The Extraction and Red Flag agents read the statements and flag risks, each with its source row."],
  ["search", "Search with page numbers", "Find the exact page where a number or statement appears, with your words highlighted."],
  ["sparkles", "Research assistant", "Ask multi-part questions. Each answer shows its steps and cites the page it came from."],
  ["layers", "Compare companies", "Line up ratios and figures side by side, with the strongest value in each row marked."],
  ["file", "Generate reports", "An executive summary and key financials, every line cited and checked."],
  ["chart", "Evaluate the agents", "Measure speed, extraction accuracy and retrieval quality, then export a report."],
];

function initialTheme() {
  const saved = store("theme", null);
  if (saved) return saved;
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export default function App() {
  const [sessions, setSessions] = useState([]);
  const [sessionsLoaded, setSessionsLoaded] = useState(false);
  const [activeId, setActiveId] = useState(null);
  const [docs, setDocs] = useState([]);
  const [docsLoading, setDocsLoading] = useState(false);
  const [fetchedAt, setFetchedAt] = useState(Date.now());
  const [tab, setTab] = useState("documents");
  const [newName, setNewName] = useState("");
  const [health, setHealth] = useState({ semantic_search: false, assistant_mode: "offline" });
  const [searched, setSearched] = useState(false);
  const [toasts, setToasts] = useState([]);
  const [theme, setTheme] = useState(initialTheme);
  const [view, setView] = useState(() => store("docs_view", "cards"));
  const [drawerId, setDrawerId] = useState(null);
  const [preset, setPreset] = useState(null);
  const [chatSeed, setChatSeed] = useState(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const toastId = useRef(0);

  const notify = useCallback((type, text) => {
    const id = ++toastId.current;
    setToasts((t) => [...t, { id, type, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), type === "error" ? 7000 : 4000);
  }, []);
  const closeToast = (id) => setToasts((t) => t.filter((x) => x.id !== id));

  useEffect(() => { document.documentElement.dataset.theme = theme; save("theme", theme); }, [theme]);
  useEffect(() => save("docs_view", view), [view]);

  const loadSessions = useCallback(async () => {
    try {
      const list = await api.listSessions();
      setSessions(list);
      setActiveId((prev) => prev ?? (list[0] ? list[0].id : null));
    } catch (e) {
      notify("error", e.message);
    } finally {
      setSessionsLoaded(true);
    }
  }, [notify]);

  const loadDocs = useCallback(async () => {
    if (activeId == null) return setDocs([]);
    try {
      setDocs(await api.listDocuments(activeId));
      setFetchedAt(Date.now());
    } catch (e) {
      notify("error", e.message);
    } finally {
      setDocsLoading(false);
    }
  }, [activeId, notify]);

  useEffect(() => { loadSessions(); api.health().then(setHealth).catch(() => {}); }, [loadSessions]);
  useEffect(() => { setSearched(false); setDrawerId(null); setDocs([]); setDocsLoading(activeId != null); loadDocs(); }, [loadDocs, activeId]);

  const busy = docs.some(isBusy);
  useEffect(() => {
    if (!busy) return undefined;
    const timer = setInterval(loadDocs, 1200);
    return () => clearInterval(timer);
  }, [busy, loadDocs]);

  const wasBusy = useRef(false);
  useEffect(() => {
    if (wasBusy.current && !busy) {
      const failed = docs.filter((d) => d.status === "failed").length;
      notify(failed ? "error" : "success", failed ? "A document failed to index. See the error on its card." : "Processing finished. Your documents are searchable and analyzed.");
    }
    wasBusy.current = busy;
    document.title = busy ? `Parsing... · ${TITLE}` : TITLE;
  }, [busy, docs, notify]);

  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") { setDrawerId(null); setMenuOpen(false); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  async function createSession(name) {
    const clean = (name || "").trim();
    if (!clean) return;
    try {
      const s = await api.createSession(clean);
      setNewName("");
      setActiveId(s.id);
      setTab("documents");
      setMenuOpen(false);
      await loadSessions();
      notify("success", `Session "${s.name}" created.`);
    } catch (err) {
      notify("error", err.message);
    }
  }

  async function renameSession(s) {
    const name = (window.prompt("Rename this research session", s.name) || "").trim();
    if (!name || name === s.name) return;
    try { await api.renameSession(s.id, name); await loadSessions(); notify("success", "Session renamed."); } catch (err) { notify("error", err.message); }
  }

  async function removeSession(s) {
    if (!window.confirm(`Delete the session "${s.name}" with its ${s.documents} document${s.documents === 1 ? "" : "s"}, chat and reports? This cannot be undone.`)) return;
    try {
      await api.deleteSession(s.id);
      if (s.id === activeId) setActiveId(null);                       // loadSessions then selects the first remaining session
      await loadSessions();
      notify("success", "Session deleted.");
    } catch (err) { notify("error", err.message); }
  }

  async function removeDoc(d) {
    if (!window.confirm(`Delete ${d.company || d.filename}? This removes the file and its index.`)) return;
    try {
      await api.deleteDocument(d.id);
      setDrawerId(null);
      notify("success", "Document deleted.");
      loadDocs();
      loadSessions();
    } catch (err) {
      notify("error", err.message);
    }
  }

  const goTo = (nextTab, ids, text) => { setPreset({ ids, text, nonce: Date.now() }); setTab(nextTab); setDrawerId(null); };
  const ask = (seed) => setChatSeed({ ...seed, nonce: Date.now() });

  const active = sessions.find((s) => s.id === activeId);
  const drawerDoc = docs.find((d) => d.id === drawerId);
  const steps = [
    { label: "Create a session", done: !!active },
    { label: "Upload a report", done: docs.length > 0 },
    { label: "Wait for analysis", done: docs.some((d) => d.analysis_status === "done") },
    { label: "Explore the results", done: searched || tab === "analysis" },
  ];

  return (
    <div className={`layout ${menuOpen ? "menu-open" : ""}`}>
      <aside className="sidebar">
        <div className="brand-row">
          <span className="logo"><Icon name="chart" size={20} /></span>
          <div><h1 className="brand">Financial Research</h1><p className="brand-sub">Multi-agent workspace</p></div>
        </div>

        <h2 className="side-title">Research sessions</h2>
        <ul className="session-list">
          {!sessionsLoaded && [0, 1].map((i) => <li key={i}><Skeleton h={38} r={9} /></li>)}
          {sessions.map((s) => (
            <li key={s.id}>
              <button className={s.id === activeId ? "session active" : "session"} onClick={() => { setActiveId(s.id); setTab("documents"); setMenuOpen(false); }}>
                <span>{s.name}</span><small>{s.documents} doc{s.documents === 1 ? "" : "s"}</small>
              </button>
              <span className="session-actions">
                <button className="icon-btn" onClick={() => renameSession(s)} aria-label={`Rename ${s.name}`} title="Rename"><Icon name="edit" size={13} /></button>
                <button className="icon-btn" onClick={() => removeSession(s)} aria-label={`Delete ${s.name}`} title="Delete"><Icon name="trash" size={13} /></button>
              </span>
            </li>
          ))}
          {sessionsLoaded && sessions.length === 0 && <li className="muted small">No sessions yet.</li>}
        </ul>

        <form onSubmit={(e) => { e.preventDefault(); createSession(newName); }} className="new-session">
          <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New session name" aria-label="New session name" />
          <button type="submit" className="primary" disabled={!newName.trim()}>Create</button>
        </form>

        <div className="side-foot">
          <div className="side-meta">
            <span title="How documents are searched">Search: <b>{health.semantic_search ? "hybrid" : "keyword"}</b></span>
            <span title="How the assistant answers">Assistant: <b>{health.assistant_mode === "ai" ? "AI" : "offline"}</b></span>
          </div>
          <button className="theme-btn" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="Toggle dark mode">
            <Icon name={theme === "dark" ? "sun" : "moon"} size={16} /> {theme === "dark" ? "Light mode" : "Dark mode"}
          </button>
          <p className="kbd-hint"><kbd>/</kbd> search · <kbd>?</kbd> assistant · <kbd>Esc</kbd> close</p>
        </div>
      </aside>
      {menuOpen && <div className="scrim mobile-only" onClick={() => setMenuOpen(false)} />}

      <main className="main">
        <div className="topbar">
          <button className="icon-btn menu-btn" onClick={() => setMenuOpen(true)} aria-label="Open menu"><Icon name="menu" size={22} /></button>
          <span className="topbar-title">{active ? active.name : "Financial Research"}</span>
        </div>
        {busy && <div className="top-progress" aria-hidden="true"><i /></div>}

        {!sessionsLoaded ? (
          <div className="stack"><Skeleton h={34} w="40%" /><Skeleton h={90} /><Skeleton h={160} /></div>
        ) : !active ? (
          <div className="welcome">
            <span className="logo big"><Icon name="chart" size={34} /></span>
            <h2>Welcome to your research workspace</h2>
            <p className="muted lead">Upload company annual reports and let the agents read them for you.<br />Find facts with page numbers, ask questions, and measure how well it works.</p>
            <button className="primary cta" onClick={() => createSession("My first research")}><Icon name="zap" size={18} /> Start a new session</button>
            <div className="features">
              {FEATURES.map(([icon, title, text]) => (
                <div className="feature" key={title}><span className="stat-icon"><Icon name={icon} size={20} /></span><h4>{title}</h4><p>{text}</p></div>
              ))}
            </div>
            <p className="muted small">Or name your own session in the sidebar. Stuck at any time? Click <b>Ask</b> at the bottom right.</p>
          </div>
        ) : (
          <>
            <header className="page-head">
              <div><p className="crumb">Research session</p><h2>{active.name}</h2></div>
              <nav className="tabs" role="tablist">
                {TABS.map(([key, label, icon]) => (
                  <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "tab active" : "tab"} onClick={() => setTab(key)}>
                    <Icon name={icon} size={15} /> {label}
                  </button>
                ))}
              </nav>
            </header>
            <Stepper steps={steps} />

            <div className="tab-body" key={tab}>
              {tab === "documents" && (
                <div className="stack">
                  <StatCards docs={docs} />
                  <UploadZone sessionId={active.id} onUploaded={() => { loadDocs(); loadSessions(); }} notify={notify} />
                  <ProcessingCards docs={docs} fetchedAt={fetchedAt} />
                  <DocumentsView docs={docs} loading={docsLoading} view={view} onView={setView} onOpen={(d) => setDrawerId(d.id)} onDelete={removeDoc} />
                </div>
              )}
              {tab === "analysis" && <AnalysisPanel docs={docs} preset={preset} notify={notify} onAsk={ask} />}
              {tab === "search" && <SearchPanel docs={docs} preset={preset} notify={notify} onSearched={() => setSearched(true)} onAsk={ask} />}
              {tab === "research" && <ResearchChat sessionId={active.id} docs={docs} preset={preset} notify={notify} />}
              {tab === "compare" && <ComparePanel sessionId={active.id} docs={docs} preset={preset} notify={notify} onResearch={(ids, text) => goTo("research", ids, text)} />}
              {tab === "report" && <ReportPanel sessionId={active.id} docs={docs} preset={preset} notify={notify} assistantMode={health.assistant_mode} />}
              {tab === "evaluation" && <EvaluationPanel docs={docs} preset={preset} notify={notify} />}
            </div>
          </>
        )}
      </main>

      {drawerDoc && (
        <DocumentDrawer doc={drawerDoc} onClose={() => setDrawerId(null)} onDelete={removeDoc}
          onAnalyze={(d) => goTo("analysis", [d.id])} onSearch={(d) => goTo("search", [d.id])} onEvaluate={(d) => goTo("evaluation", [d.id])}
          onAsk={(d) => { setDrawerId(null); ask({ text: "", docIds: [d.id] }); }} />
      )}
      <Toasts toasts={toasts} onClose={closeToast} />
      <HelpChat sessionId={activeId} tab={tab} docs={docs} mode={health.assistant_mode} seed={chatSeed} onNavigate={setTab} notify={notify} />
    </div>
  );
}
