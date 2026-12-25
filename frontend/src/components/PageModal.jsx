import { useEffect, useState } from "react";
import { api } from "../api.js";
import Highlight from "./Highlight.jsx";
import Icon, { Spinner } from "./Icons.jsx";

export default function PageModal({ docId, page, title, query, exact, onClose }) {
  const [state, setState] = useState({ loading: true, text: "", error: "" });

  useEffect(() => {
    let alive = true;
    api.getPage(docId, page)
      .then((r) => alive && setState({ loading: false, text: r.text, error: "" }))
      .catch((e) => alive && setState({ loading: false, text: "", error: e.message }));
    return () => { alive = false; };
  }, [docId, page]);

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <header>
          <h3>{title} · page {page}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="Close"><Icon name="close" size={18} /></button>
        </header>
        {state.loading && <p className="muted"><Spinner small /> Loading page...</p>}
        {state.error && <p className="err-text">{state.error}</p>}
        {!state.loading && !state.error && <pre className="page-text"><Highlight text={state.text} query={query} exact={exact} /></pre>}
      </div>
    </div>
  );
}
