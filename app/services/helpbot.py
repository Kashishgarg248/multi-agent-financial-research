"""Help chatbot: explains how to use the workspace.
It answers from a built-in knowledge base (ranked with BM25) and also looks at the live state of the user's
documents, so it can say what is happening right now or why an upload failed. No LLM and no internet needed."""
import json
import difflib
import re

from app.agents import document_agent
from app import db
from app.services import bm25, llm, statements, store

DEFAULT_CHIPS = ["How do I get started?", "How do I upload a report?", "What do the statuses mean?",
                 "How do I run the evaluation?"]

KB = [
    {"id": "greeting", "title": "Greeting", "q": "hi hello hey help start assistant who are you what can you do",
     "a": "Hi! I'm the workspace guide. I can explain how to upload reports, what each status means, how search "
          "and the evaluation work, and I can check what is happening with your documents right now.\n\nWhat would you like to do?",
     "s": DEFAULT_CHIPS},
    {"id": "what_is", "title": "What is this app", "q": "what is this app purpose what does it do about project overview financial research",
     "a": "This is a **multi-agent financial research workspace**. You upload company annual reports (PDF), and the "
          "**Document Agent** reads them, splits them into page-level chunks and indexes them, so you can find exact "
          "facts with page numbers. Later milestones add agents for metrics, red flags, comparison and reports.",
     "s": ["How does it work?", "How do I get started?", "What are the other agents?"]},
    {"id": "get_started", "title": "Getting started", "q": "get started first steps begin how to use quick start tutorial guide how do i use",
     "a": "The quickest way to start:\n- **1. Create a session** in the sidebar (for example \"IT sector study\").\n"
          "- **2. Upload a PDF** in the Documents tab and enter the company and fiscal year.\n"
          "- **3. Wait for Indexed.** The progress card shows what the parser is doing.\n"
          "- **4. Search** in the Retrieval test tab to check the pages returned.\n"
          "- **5. Evaluate** in the Evaluation tab to get a performance report.",
     "s": ["How do I upload a report?", "How do I search?", "How do I run the evaluation?"],
     "action": {"label": "Open Documents", "tab": "documents"}},
    {"id": "session", "title": "Sessions", "q": "session create new session switch rename what is a session workspace sidebar",
     "a": "A **session** is a named research workspace, such as \"IT sector study\". Create one with the box in the "
          "sidebar and click it to switch. Uploaded documents belong to the session you uploaded them in. "
          "Seed documents (pre-loaded reports) appear in every session.",
     "s": ["What are seed documents?", "How do I upload a report?"]},
    {"id": "upload", "title": "Uploading a report", "q": "upload add report pdf document file how to upload choose drag drop attach",
     "a": "To upload: open the **Documents** tab, drag a PDF onto the upload box (or click it to browse), enter the "
          "**company** and **fiscal year**, then click **Upload and index**. A progress card shows the upload, then "
          "the parser reading page by page. PDFs must contain real text (not scans) and be under 50 MB.",
     "s": ["How long does it take?", "Why did my upload fail?", "What do the statuses mean?"],
     "action": {"label": "Open Documents", "tab": "documents"}},
    {"id": "fields", "title": "Company and fiscal year", "q": "company name fiscal year required why field label enter",
     "a": "The company name and fiscal year label each document (for example **Infosys**, **FY2025**). They appear in "
          "search results and reports so you can tell documents apart, and later agents use them to compare companies. "
          "The company name is required; the fiscal year is optional but recommended.",
     "s": ["How do I upload a report?", "How do I search?"]},
    {"id": "statuses", "title": "What the statuses mean", "q": "status statuses meaning queued validating reading pages chunking embedding indexing indexed failed what does mean",
     "a": "Each document moves through these stages:\n- **Queued:** waiting to start.\n- **Validating:** checking the file is a readable PDF.\n"
          "- **Reading pages:** extracting the text page by page (the slowest step).\n- **Chunking:** splitting pages into searchable pieces.\n"
          "- **Embedding:** optional semantic vectors, only if a Gemini key is set.\n- **Indexing:** saving to the search index.\n"
          "- **Indexed:** ready to search.\n- **Failed:** something went wrong; the error is shown on the row.",
     "s": ["How long does it take?", "Why did my upload fail?"]},
    {"id": "time", "title": "How long it takes", "q": "how long slow slow slowly taking time loading stuck parsing wait waiting progress eta minutes speed hang frozen upload is slow",
     "a": "Time depends on the number of pages. The parser reads each page in pure Python, so a 300-page annual report "
          "can take a few minutes. The progress card shows the current page and an estimated time left. You can keep "
          "using the app while it works.\n\nTip: for quick demos, upload a smaller financial-statements PDF.",
     "s": ["What do the statuses mean?", "Why did my upload fail?"]},
    {"id": "failed", "title": "Why an upload can fail", "q": "failed fail error upload failed not working problem broken cannot upload why did my upload fail",
     "a": "Common reasons an upload fails:\n- **Scanned PDF:** it has no real text, only images.\n- **Password-protected** or encrypted PDF.\n"
          "- **File over 50 MB**, or a corrupted file.\n- The file is not a PDF.\n\nThe exact reason is shown in red on the document's row.",
     "s": ["Can I use a scanned PDF?", "Can I use a password-protected PDF?", "What is the file size limit?"]},
    {"id": "scanned", "title": "Scanned PDFs", "q": "scanned scanned scan scans pdf image images no text ocr photo no extractable text can i use a scanned pdf",
     "a": "Scanned PDFs are pictures of pages, so there is no text to read, and the upload fails with \"No extractable "
          "text\". Download the text version of the report (most companies publish one on their investor-relations page). "
          "OCR support is not included yet.",
     "s": ["Why did my upload fail?", "What is the file size limit?"]},
    {"id": "password", "title": "Password-protected PDFs", "q": "password password protected encrypted locked pdf secure can i use a password protected pdf",
     "a": "Password-protected PDFs can't be read. Remove the protection in a PDF viewer (File > Properties > Security, "
          "or print to a new PDF) and upload the unlocked copy.",
     "s": ["Why did my upload fail?", "How do I upload a report?"]},
    {"id": "size", "title": "File size limit", "q": "file size limit too large big maximum mb megabytes 50",
     "a": "The upload limit is **50 MB** per PDF. If your report is larger, upload the financial-statements-only PDF, "
          "or split the report.",
     "s": ["How do I upload a report?", "How long does it take?"]},
    {"id": "search", "title": "Searching documents", "q": "search retrieval test query find look up how to search words keyword pages page",
     "a": "Open the **Retrieval test** tab, tick the documents to search, type what you are looking for (for example "
          "\"total revenue from operations\") and click **Search**. Each result shows the company, the **page number**, "
          "the matching text with your words highlighted, and a relevance bar. Click **View full page** to read the whole page.",
     "s": ["What does the relevance score mean?", "Why are there no results?"],
     "action": {"label": "Open Retrieval test", "tab": "search"}},
    {"id": "relevance", "title": "Relevance score", "q": "relevance percentage score bar percent meaning what does mean results page badge similarity",
     "a": "The relevance bar is **relative**: the best result is 100% and the others are shown compared with it. "
          "It is not a probability. The page badge tells you exactly where the text comes from.",
     "s": ["How do I search?", "Why are there no results?"]},
    {"id": "no_results", "title": "No search results", "q": "no results nothing found not returned empty search not working no matching passages zero",
     "a": "If a search finds nothing:\n- Use words that are **printed in the report** (for example \"borrowings\", \"revenue from operations\").\n"
          "- Try fewer, more specific words.\n- Make sure the right documents are ticked and show **Indexed**.\n"
          "Keyword search matches words, not meanings, so synonyms may not match.",
     "s": ["How do I search?", "What is semantic search?"]},
    {"id": "page_view", "title": "Viewing a full page", "q": "view full page see whole page text read page modal open",
     "a": "Click **View full page** under any search result to read the full text of that page, with table rows kept on one line.",
     "s": ["How do I search?"]},
    {"id": "delete", "title": "Deleting a document", "q": "delete remove document erase uploaded file trash",
     "a": "Click **Delete** at the end of the document's row. This removes the file and its search index. "
          "Seed documents cannot be deleted.",
     "s": ["What are seed documents?", "How do I upload a report?"]},
    {"id": "seed", "title": "Seed documents", "q": "seed documents preloaded sample reports pre loaded ingest seed demo companies",
     "a": "Seed documents are pre-loaded annual reports that every session can use. Put the PDFs in the `seed_docs` folder "
          "(see its README for names and links) and run `python -m scripts.ingest_seed`. They show a **seed** tag.",
     "s": ["How do I get started?", "How do I upload a report?"]},
    {"id": "evaluation", "title": "Running the evaluation", "q": "evaluation report performance accuracy metrics evaluate agent download pdf run test quality benchmark",
     "a": "Open the **Evaluation** tab, tick the indexed documents, choose how many test queries per document and click "
          "**Run evaluation**. You get ingestion speed, parsing quality and retrieval accuracy, plus recommendations. "
          "Click **Open report** for a printable version and use your browser's Print > Save as PDF.",
     "s": ["What do Hit@1 and MRR mean?", "How do I search?"],
     "action": {"label": "Open Evaluation", "tab": "evaluation"}},
    {"id": "metrics", "title": "Evaluation metrics", "q": "hit@1 hit@3 hit@5 mrr meaning metrics explain recall precision rank latency pages per second",
     "a": "- **Hit@k:** how often the correct page is among the top k results.\n- **MRR:** the average of 1 / rank of the correct page "
          "(1.0 means it is always first).\n- **Pages/second:** parsing speed.\n- **Search latency:** how long a query takes.\n"
          "The test queries are built automatically from each document's own text (a known-item test).",
     "s": ["How do I run the evaluation?"]},
    {"id": "semantic", "title": "Semantic search", "q": "semantic hybrid embeddings api key gemini meaning synonyms vector bm25 keyword search mode",
     "a": "By default the app uses **keyword (BM25)** search, which works offline. To add **semantic** search, create a free "
          "Gemini API key, put `GEMINI_API_KEY=...` in the `.env` file and restart `python run.py`. New uploads then use "
          "hybrid search. If the service is unreachable, indexing falls back to keyword search automatically.",
     "s": ["Why are there no results?", "How does it work?"]},
    {"id": "how_works", "title": "How it works", "q": "how does it work under the hood document agent pipeline chunk parse orchestrator architecture",
     "a": "The **Document Agent** validates the PDF, extracts the text page by page, splits it into chunks that never cross a "
          "page boundary (so every result has an exact page number), and indexes them. A small orchestrator runs it and "
          "stops the pipeline if it fails.",
     "s": ["What are the other agents?", "What do the statuses mean?"]},
    {"id": "agents", "title": "Other agents", "q": "other agents extraction red flag comparison research report agent milestone coming next future",
     "a": "Planned for later milestones: **Extraction Agent** (key metrics and ratios), **Red Flag Agent** (risks and anomalies), "
          "**Comparison Agent** (peer benchmarking), **Research Agent** (cited answers) and **Report Agent** (PDF report). "
          "They build on the page-level index created now.",
     "s": ["How does it work?", "How do I get started?"]},
    {"id": "server", "title": "Cannot reach the server", "q": "cannot reach server not running terminal run.py stopped offline connection refused closed",
     "a": "If you see \"Cannot reach the server\", the terminal running `python run.py` was closed or stopped. Open a terminal "
          "in the project folder, run `.venv\\Scripts\\activate` and then `python run.py`, and refresh this page.",
     "s": ["How do I get started?"]},
    {"id": "theme", "title": "Dark mode", "q": "dark mode theme light night colors appearance",
     "a": "Use the sun/moon button at the bottom of the sidebar to switch between light and dark mode. Your choice is remembered.",
     "s": ["How do I get started?"]},
    {"id": "privacy", "title": "Where data is stored", "q": "data stored where privacy private local uploaded files safe secure save database folder",
     "a": "Everything stays on your computer: uploaded PDFs are in `data/uploads` and the index is in `data/app.db`. "
          "Nothing is sent anywhere, unless you add a Gemini key for semantic search (then chunk text is sent to Google for embedding).",
     "s": ["What is semantic search?", "How do I delete a document?"]},
    {"id": "compare", "title": "Comparing companies", "q": "compare companies compare multiple benchmark peer side by side",
     "a": "Automatic company comparison arrives with the Comparison Agent in a later milestone. For now you can tick several "
          "documents in the **Retrieval test** tab and search across them; each result shows which company it came from.",
     "s": ["What are the other agents?", "How do I search?"]},
    {"id": "ask_docs", "title": "Asking questions about your documents", "q": "can i ask questions about my documents chat with my documents ask the assistant talk to documents question answering",
     "a": "Yes! Just ask in plain language, for example **\"What were Alpha's borrowings?\"** or **\"Summarize page 12\"**. I search your indexed "
          "documents and answer with **page references** you can click. Use the **Ask about** menu in this chat to choose which documents to use. "
          "With a Gemini key I write a short answer; without one I show the exact lines from the report.",
     "s": ["What is AI mode?", "How do I search?"]},
    {"id": "ai_mode", "title": "AI mode and offline mode", "q": "ai mode offline mode gemini key api key enable ai written answers llm language model assistant smarter better answers",
     "a": "The assistant has two modes:\n- **Offline mode (default):** no key needed. It answers app questions and shows the exact matching lines from your documents with page numbers.\n"
          "- **AI mode:** add `GEMINI_API_KEY=...` to the `.env` file and restart. Answers are then written in full sentences, but only from your documents, and "
          "every answer must cite a page. Numbers that are not in the cited text are rejected.\n\nIn AI mode, the relevant passages are sent to Google to write the answer.",
     "s": ["Where is my data stored?", "Can I ask questions about my documents?"]},
    {"id": "analysis_tab", "title": "Viewing metrics, ratios and red flags", "q": "analysis tab metrics ratios red flags extraction agent key financials where see results pipeline orchestration view re-run analysis",
     "a": "Open the **Analysis** tab and choose a document. You will see:\n- **The agent pipeline:** Document, Extraction and Red Flag agents with status and time.\n"
          "- **Key figures** read from the financial statements, each with its page and the original row.\n- **Ratios** calculated by the software (never by AI).\n"
          "- **Red flags** with severity and the evidence behind them.\n\nYou can also ask me, for example **\"What are Alpha's red flags?\"** or **\"What is the debt to equity?\"**.",
     "s": ["How are the numbers checked?", "How do I run the evaluation?"], "action": {"label": "Open Analysis", "tab": "analysis"}},
    {"id": "how_checked", "title": "How the numbers are checked", "q": "how are numbers checked accurate accuracy trust verified verification confidence low medium high warning sanity extraction correct wrong",
     "a": "Every figure is read from a table row in the report and keeps its **page number and the original row**, so you can verify it. The software then:\n"
          "- prefers **consolidated** statements over standalone ones and detects the **unit** (for example Rs. in crore),\n- checks the number really appears in its source row,\n"
          "- applies **sanity checks** (for example current assets cannot exceed total assets) and marks doubtful figures **low confidence**,\n"
          "- calculates ratios itself and ignores low-confidence figures.\n\nIn the Evaluation tab you can type the true values to measure extraction accuracy.",
     "s": ["How do I run the evaluation?", "Viewing metrics, ratios and red flags"]},
    {"id": "thanks", "title": "Thanks", "q": "thanks thank you great ok cool awesome nice bye",
     "a": "You're welcome! Ask me anything else about using the workspace.", "s": DEFAULT_CHIPS},
]

TAB_HELP = {
    "analysis": "You are on the **Analysis** tab: see the agent pipeline, the key figures read from the statements, ratios and red flags for a document.",
    "documents": "You are on the **Documents** tab: upload reports, watch the parser's progress and manage your documents.",
    "search": "You are on the **Retrieval test** tab: search the indexed documents and check which pages come back.",
    "evaluation": "You are on the **Evaluation** tab: run the agent performance evaluation and open the report.",
}


class _Entry:
    def __init__(self, e):
        self.entry = e
        self.tf, self.length = bm25.term_freqs(f"{e['title']} {e['q']}")


_INDEX = [_Entry(e) for e in KB]
_STATUS_RE = re.compile(r"\b(status|progress|ready yet|done yet|finished|happening|processing|how many (docs|documents))\b", re.I)
_FAIL_RE = re.compile(r"\b(fail|failed|failure|error|broke|broken|not working|didn'?t work|stuck|problem)\b", re.I)
_HERE_RE = re.compile(r"\b(what can i do|this (page|tab|screen)|where am i|current tab)\b", re.I)

LABEL = {"uploaded": "queued", "validating": "validating", "parsing": "reading pages", "chunking": "chunking",
         "embedding": "embedding", "indexing": "indexing", "indexed": "indexed", "failed": "failed"}


def _name(d: dict) -> str:
    return f"{d.get('company') or d['filename']} {d.get('fiscal_year') or ''}".strip()


def _fix_for(error: str) -> str:
    e = (error or "").lower()
    if "extractable" in e or "scanned" in e:
        return "It looks like a scanned PDF with no text. Use the text version of the report."
    if "password" in e or "encrypted" in e:
        return "It is protected. Remove the password and upload the unlocked copy."
    if "larger than" in e:
        return "It is over the size limit. Use a smaller financial-statements PDF."
    if "readable" in e or "pdf" in e:
        return "The file may be corrupted or not a real PDF. Download it again."
    return "Try uploading it again; if it keeps failing, check the file opens in a PDF viewer."


def _state_answer(message: str, docs: list[dict]) -> dict | None:
    failed = [d for d in docs if d["status"] == "failed"]
    busy = [d for d in docs if d["status"] not in ("indexed", "failed")]
    if _FAIL_RE.search(message):
        if failed:
            lines = [f"- **{_name(d)}**: {d['error'] or 'unknown error'}. {_fix_for(d['error'])}" for d in failed]
            return {"answer": f"I found {len(failed)} failed document{'s' if len(failed) > 1 else ''}:\n" + "\n".join(lines),
                    "suggestions": ["Can I use a scanned PDF?", "What is the file size limit?"],
                    "action": {"label": "Open Documents", "tab": "documents"}, "matched": "state_failed"}
        if busy:
            return {"answer": "Nothing has failed. "
                              f"{len(busy)} document{'s are' if len(busy) > 1 else ' is'} still being processed, so please wait for it to finish.",
                    "suggestions": ["How long does it take?"], "action": None, "matched": "state_busy"}
        return None   # no failed documents: fall through to the general explanation
    if _STATUS_RE.search(message):
        if not docs:
            return {"answer": "You have no documents in this session yet. Upload a PDF in the Documents tab to begin.",
                    "suggestions": ["How do I upload a report?"], "action": {"label": "Open Documents", "tab": "documents"},
                    "matched": "state_empty"}
        lines = []
        for d in docs:
            extra = f" ({d['detail']}, {d['progress']}%)" if d["status"] not in ("indexed", "failed") and d.get("detail") else ""
            lines.append(f"- **{_name(d)}**: {LABEL.get(d['status'], d['status'])}{extra}")
        done = sum(d["status"] == "indexed" for d in docs)
        return {"answer": f"You have {len(docs)} document{'s' if len(docs) != 1 else ''} ({done} ready to search):\n" + "\n".join(lines),
                "suggestions": ["How long does it take?", "What do the statuses mean?"], "action": None, "matched": "state_status"}
    return None



# ====================================================================================================
# Answers from the Extraction / Red Flag agents (structured data, always with page references)
# ====================================================================================================
_GUIDE_RE = re.compile(r"\b(how (?:do|can|to|does)|where (?:do|can|is)|can i|what does .* mean)\b", re.I)
_FLAG_RE = re.compile(r"\b(red flags?|risks?|anomal\w+|warning signs?|concerns?|problems? with)\b", re.I)
_RATIO_WORDS = [("operating margin", "operating_margin_pct"), ("ebit margin", "operating_margin_pct"), ("net margin", "net_margin_pct"),
                ("profit margin", "net_margin_pct"), ("debt to equity", "debt_to_equity"), ("debt-to-equity", "debt_to_equity"),
                ("leverage", "debt_to_equity"), ("current ratio", "current_ratio"), ("return on equity", "roe_pct"), ("roe", "roe_pct"),
                ("return on assets", "roa_pct"), ("roa", "roa_pct"), ("interest coverage", "interest_coverage"), ("free cash flow", "free_cash_flow"),
                ("revenue growth", "revenue_growth_pct"), ("cagr", "revenue_cagr_pct"), ("sales growth", "revenue_growth_pct"), ("profit growth", "net_profit_growth_pct"),
                ("cash conversion", "ocf_to_net_profit")]
_METRIC_WORDS = [("profit before tax", ["profit_before_tax"]), ("profit after tax", ["net_profit"]), ("profit for the year", ["net_profit"]),
                 ("net profit", ["net_profit"]), ("net income", ["net_profit"]), ("revenue", ["revenue"]), ("net sales", ["revenue"]),
                 ("finance cost", ["interest_expense"]), ("interest expense", ["interest_expense"]), ("total assets", ["total_assets"]),
                 ("total equity", ["total_equity"]), ("shareholders' equity", ["total_equity"]), ("current assets", ["current_assets"]),
                 ("current liabilities", ["current_liabilities"]), ("borrowings", ["borrowings_total", "borrowings_noncurrent", "borrowings_current"]),
                 ("operating cash flow", ["operating_cash_flow"]), ("cash flow from operat", ["operating_cash_flow"]),
                 ("capex", ["capex"]), ("capital expenditure", ["capex"]), ("earnings per share", ["eps"]), ("eps", ["eps"]), ("dividend", ["dividend_per_share"]), ("contingent liabilit", ["contingent_liabilities"]), ("cash and cash equivalents", ["cash"])]
_RATIO_LABEL = {"net_margin_pct": ("Net margin", "%"), "operating_margin_pct": ("Operating (EBIT) margin", "%"), "roe_pct": ("Return on equity", "%"),
                "roa_pct": ("Return on assets", "%"), "debt_to_equity": ("Debt to equity", "x"), "current_ratio": ("Current ratio", "x"),
                "interest_coverage": ("Interest coverage", "x"), "free_cash_flow": ("Free cash flow", ""), "revenue_growth_pct": ("Revenue growth", "%"), "revenue_cagr_pct": ("Revenue CAGR", "%"), "net_profit_cagr_pct": ("Net profit CAGR", "%"),
                "net_profit_growth_pct": ("Net profit growth", "%"), "ocf_to_net_profit": ("Cash conversion (OCF / net profit)", "x")}


def _num(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def _fmt_ratio(name: str, v: float) -> str:
    unit = _RATIO_LABEL[name][1]
    return f"{v:.1f}%" if unit == "%" else f"{v:.2f}x" if unit == "x" else _num(v)


def _analysis_answer(message: str, scope: list[dict]) -> dict | None:
    if _GUIDE_RE.search(message):
        return None
    m = message.lower()
    sources: list[dict] = []

    def src(d: dict, page, quote) -> str:
        sources.append({"id": f"S{len(sources) + 1}", "document_id": d["id"], "company": d.get("company"), "fiscal_year": d.get("fiscal_year"),
                        "page": page, "label": f"{_name(d)} · p.{page}", "snippet": (quote or "")[:300]})
        return f"[S{len(sources)}]"

    lines: list[str] = []
    if _FLAG_RE.search(m):
        for d in scope[:4]:
            if d.get("analysis_status") not in ("done", "partial"):
                continue
            flags = db.rows("SELECT category, severity, description, page, quote FROM red_flags WHERE document_id=? "
                            "ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END LIMIT 6", (d["id"],))
            if not flags:
                lines.append(f"**{_name(d)}**: no red flags were detected.")
                continue
            total = db.one("SELECT COUNT(*) AS n FROM red_flags WHERE document_id=?", (d["id"],))["n"]
            more = f" (showing the {len(flags)} most severe)" if total > len(flags) else ""
            lines.append(f"**{_name(d)}**: {total} flag{'s' if total != 1 else ''}{more}")
            for f in flags:
                tag = src(d, f["page"], f["quote"]) if f["page"] else ""
                lines.append(f"- **{f['severity'].upper()}** {f['category'].replace('_', ' ')}: {f['description']} {tag}")
        if lines:
            return {"answer": "Here is what the Red Flag Agent found:\n" + "\n".join(lines), "sources": sources}
        return None

    if re.search(r"\b(trend|over the years|history|historical|cagr|five[- ]year|ten[- ]year|growth over)\b", m):
        want = next((v for w, v in _METRIC_WORDS if re.search(rf"\b{re.escape(w)}", m)), ["revenue"])
        for d in scope[:4]:
            for metric in want:
                pts = db.rows("SELECT label, value, unit, page, quote, kind FROM trends WHERE document_id=? AND metric=? ORDER BY ord", (d["id"], metric))
                if len(pts) < 2:
                    continue
                series = " → ".join(f"{p['label']}: {_num(p['value'])}" for p in pts)
                extra = ""
                if pts[0]["kind"] == "table" and len(pts) >= 3 and pts[0]["value"] and pts[0]["value"] > 0 and pts[-1]["value"] > 0:
                    extra = f" (compound annual growth {((pts[-1]['value'] / pts[0]['value']) ** (1 / (len(pts) - 1)) - 1) * 100:.1f}%)"
                lines.append(f"- **{_name(d)}** · {statements.LABELS[metric]} ({pts[0]['unit'] or 'unit unknown'}): {series}{extra} {src(d, pts[0]['page'], pts[0]['quote'])}")
        if lines:
            return {"answer": "Trend read from the report:\n" + "\n".join(lines), "sources": sources}

    ratio = next((r for w, r in _RATIO_WORDS if re.search(rf"\b{re.escape(w)}\b", m)), None)
    if ratio:
        for d in scope[:4]:
            rows = {r["period"]: r for r in db.rows("SELECT * FROM ratios WHERE document_id=? AND name=?", (d["id"], ratio))}
            if "current" not in rows:
                continue
            cur = rows["current"]
            first = json.loads(cur["inputs_json"] or "[]")
            q = db.one("SELECT page, quote FROM metrics WHERE document_id=? AND metric=? AND period=?", (d["id"], first[0][0], first[0][1])) if first else None
            tag = src(d, q["page"], q["quote"]) if q else ""
            prev = f" (previous year {_fmt_ratio(ratio, rows['previous']['value'])})" if "previous" in rows else ""
            lines.append(f"- **{_name(d)}** · {_RATIO_LABEL[ratio][0]}: **{_fmt_ratio(ratio, cur['value'])}**{prev}. Calculated as `{cur['formula']}` {tag}")
        if lines:
            return {"answer": "Calculated by the software from the extracted figures:\n" + "\n".join(lines), "sources": sources}
        return None

    names = next((v for w, v in _METRIC_WORDS if re.search(rf"\b{re.escape(w)}", m)), None)
    if names:
        for d in scope[:4]:
            for metric in names:
                rows = {r["period"]: r for r in db.rows("SELECT * FROM metrics WHERE document_id=? AND metric=? AND confidence != 'low'", (d["id"], metric))}
                if "current" not in rows:
                    continue
                cur = rows["current"]
                unit = f" {cur['unit']}" if cur["unit"] else ""
                prev = f" (previous year {_num(rows['previous']['value'])})" if "previous" in rows and rows["previous"]["value"] is not None else ""
                lines.append(f"- **{_name(d)}** · {statements.LABELS[metric]}: **{_num(cur['value'])}{unit}**{prev} {src(d, cur['page'], cur['quote'])}")
        if lines:
            return {"answer": "Read from the financial statements:\n" + "\n".join(lines), "sources": sources}
    return None


# ====================================================================================================
# Smarter answering: typo tolerance, questions about the documents, follow-ups, optional AI
# ====================================================================================================
_VOCAB = sorted({w for e in KB for w in re.findall(r"[a-z]{4,}", f"{e['title']} {e['q']}".lower())})
_PAGE_RE = re.compile(r"\b(?:summari[sz]e|summary of|show|read|explain|what(?:'s| is| does)?(?: on| in)?)\b.*?\bpage\s*(\d{1,4})\b", re.I)
_FOLLOW_RE = re.compile(r"\b(it|its|that|those|them|they|this|these|same|also|and what about|what about)\b", re.I)
NOT_FOUND = ("I couldn't find that in the selected documents. Try different words (as printed in the report), "
             "or choose more documents in the **Ask about** menu.")

DOC_SYSTEM = ("You are a careful assistant inside a financial research workspace. Answer ONLY from the numbered sources.\n"
              "Rules: 1) After every factual sentence add the source ids, like [S1] or [S2][S3]. 2) Never use outside knowledge and never "
              "calculate or estimate numbers; copy numbers and units exactly. 3) Name the company and year each fact belongs to. "
              "4) Be concise; use short bullets for several facts. 5) If the sources do not contain the answer, reply with exactly: NOT_FOUND")
HELP_SYSTEM = ("You are the help assistant of a financial research workspace app (upload PDF annual reports, they are parsed and indexed, "
               "then searched and evaluated). Answer ONLY questions about using this app, using the guide below and the user's live state. "
               "Be brief and practical. If the question is unrelated to the app, say you can only help with the workspace.")


# Conversational filler that says nothing about the topic: ignored when judging how well a source matches a question.
FILLER = {"tell", "about", "show", "give", "please", "explain", "describe", "list", "find", "get", "can", "you", "would", "like",
          "know", "want", "see", "any", "there", "have", "has", "had", "company", "companies", "year", "years", "report", "reports",
          "document", "documents", "say", "says", "said", "information", "info", "details", "detail", "me", "my", "our", "we", "i"}


def _topic_terms(text: str) -> set[str]:
    return {t for t in bm25.tokenize(text) if t not in FILLER}


def _correct(message: str) -> str:
    """Fix small typos using the words in the knowledge base ('uplaod' -> 'upload')."""
    out = []
    for w in re.findall(r"\S+", message):
        core = re.sub(r"[^a-zA-Z]", "", w).lower()
        if len(core) >= 4 and core not in _VOCAB and core not in bm25.STOP:
            m = difflib.get_close_matches(core, _VOCAB, n=1, cutoff=0.8)
            if m:
                w = m[0]
        out.append(w)
    return " ".join(out)


def _kb_match(message: str) -> tuple[dict | None, float, float]:
    """Best guide entry, its BM25 score, and coverage = share of the question's words that the entry contains.
    Coverage is what separates 'how do I upload a report' (help) from 'profit for the year' (a document question)."""
    fixed = _correct(message)
    ranked = bm25.rank(fixed, _INDEX)
    if not ranked:
        return None, 0.0, 0.0
    terms = _topic_terms(fixed)
    top = _INDEX[ranked[0][0]]
    return top.entry, ranked[0][1], (len(terms & set(top.tf)) / len(terms) if terms else 0.0)


def _history_text(history: list[dict]) -> str:
    return "\n".join(f"{'User' if h.get('role') == 'user' else 'Assistant'}: {str(h.get('text', ''))[:400]}" for h in history[-4:])


def _search_query(message: str, history: list[dict]) -> str:
    """Follow-ups such as 'and what about last year?' borrow the words of the previous user question."""
    prev = next((h["text"] for h in reversed(history) if h.get("role") == "user"), "")
    if prev and (len(bm25.tokenize(message)) <= 3 or _FOLLOW_RE.search(message)):
        return f"{prev} {message}"
    return message


def _evidence(query: str, results: list[dict]) -> float:
    terms = _topic_terms(query)
    if not terms:
        return 0.0
    return max((len(terms & set(bm25.tokenize(r["text"]))) / len(terms) for r in results[:3]), default=0.0)


def _best_lines(text: str, query: str, n: int = 2) -> list[str]:
    terms = set(bm25.tokenize(query))
    scored = []
    for i, line in enumerate(text.split("\n")):
        toks = set(bm25.tokenize(line))
        sc = len(terms & toks) + (0.5 if re.search(r"\d", line) and terms & toks else 0)
        if sc > 0:
            scored.append((sc, i, line.strip()))
    best = sorted(scored, key=lambda x: (-x[0], x[1]))[:n]
    return [line for _, _, line in sorted(best, key=lambda x: x[1])]


def _label(r: dict) -> str:
    return f"{r.get('company') or 'Document'} {r.get('fiscal_year') or ''}".strip()


def _sources(results: list[dict], query: str) -> list[dict]:
    out = []
    for i, r in enumerate(results, start=1):
        lines = _best_lines(r["text"], query, 1)
        out.append({"id": f"S{i}", "document_id": r["document_id"], "company": r.get("company"), "fiscal_year": r.get("fiscal_year"),
                    "page": r["page"], "label": f"{_label(r)} · p.{r['page']}",
                    "snippet": (lines[0] if lines else r["text"][:200])[:300]})
    return out


def _extractive(query: str, results: list[dict], note: str | None = None) -> dict:
    picked, seen = [], set()
    for r in results:
        key = (r["document_id"], r["page"])
        if key not in seen:
            seen.add(key)
            picked.append(r)
        if len(picked) == 3:
            break
    lines = []
    for i, r in enumerate(picked, start=1):
        best = _best_lines(r["text"], query, 2) or [r["text"].split("\n")[0]]
        shown = " / ".join(b.replace("`", "'")[:220] for b in best)
        lines.append(f"- **{_label(r)}, page {r['page']}** [S{i}]: `{shown}`")
    text = "Here is what your documents say:\n" + "\n".join(lines)
    if note:
        text += f"\n\nNote: {note}"
    return {"answer": text, "sources": _sources(picked, query)}


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers_supported(answer: str, source_text: str) -> bool:
    hay = re.sub(r"(?<=\d),(?=\d)", "", source_text)
    for tok in _NUM.findall(re.sub(r"\[S\d+\]", "", answer)):
        t = tok.rstrip(",.").replace(",", "")
        digits = t.replace(".", "")
        if (len(digits) < 3 and "." not in t) or (len(digits) == 4 and "." not in t and 1900 <= int(digits) <= 2100):
            continue
        if t not in hay:
            return False
    return True


class _Reject(Exception):
    pass


def _ai_doc_answer(question: str, history: list[dict], results: list[dict]) -> dict:
    results = results[:6]
    ctx = "\n\n".join(f"[S{i}] {_label(r)} | page {r['page']}\n{r['text'][:1500]}" for i, r in enumerate(results, start=1))
    raw = llm.generate(DOC_SYSTEM, f"Conversation so far:\n{_history_text(history) or '(none)'}\n\nQuestion: {question}\n\nSources:\n{ctx}")
    if "NOT_FOUND" in raw:
        return {"answer": NOT_FOUND, "sources": []}
    by_id = {f"S{i}": r for i, r in enumerate(results, start=1)}
    used: list[str] = []

    def fix(m):
        ids = re.findall(r"S\d+", m.group(1))
        if not ids:
            return m.group(0)
        valid = [i for i in ids if i in by_id]
        used.extend(i for i in valid if i not in used)
        return "".join(f"[{i}]" for i in valid)

    cleaned = re.sub(r"\[([^\]]*)\]", fix, raw).strip()
    if not used:
        raise _Reject("no valid citation")
    if not _numbers_supported(cleaned, " ".join(by_id[i]["text"] for i in used)):
        raise _Reject("number not in the cited text")
    used.sort(key=lambda x: int(x[1:]))
    return {"answer": cleaned, "sources": [s for s in _sources(results, question) if s["id"] in used]}


def _answer_from_documents(message: str, history: list[dict], results: list[dict]) -> dict:
    query = _search_query(message, history)
    if llm.enabled():
        try:
            out = _ai_doc_answer(message, history, results)
            return {**out, "mode": "docs-ai"}
        except _Reject as e:
            out = _extractive(query, results, f"The written answer failed my fact check ({e}), so I'm showing the exact lines instead.")
        except llm.LLMError:
            out = _extractive(query, results, "The AI service is unavailable right now, so I'm showing the exact lines instead.")
        return {**out, "mode": "docs-extract"}
    return {**_extractive(query, results), "mode": "docs-extract"}


def _page_answer(page: int, docs: list[dict], message: str) -> dict | None:
    """'Summarize page 12' / 'what is on page 3 of Alpha'"""
    named = [d for d in docs if (d.get("company") or "").lower() in message.lower()] or docs
    for d in named:
        text = store.page_text(d["id"], page)
        if not text:
            continue
        src = [{"id": "S1", "document_id": d["id"], "company": d.get("company"), "fiscal_year": d.get("fiscal_year"), "page": page,
                "label": f"{_name(d)} · p.{page}", "snippet": text.split("\n")[0][:300]}]
        if llm.enabled():
            try:
                raw = llm.generate(DOC_SYSTEM, f"Question: Summarize this page in 3 to 5 short bullets.\n\nSources:\n[S1] {_name(d)} | page {page}\n{text[:4000]}")
                if "NOT_FOUND" not in raw and "[S1]" in raw and _numbers_supported(raw, text):
                    return {"answer": raw, "sources": src, "mode": "docs-ai"}
            except llm.LLMError:
                pass
        lines = text.split("\n")[:10]
        body = "\n".join(f"- `{l.replace(chr(96), chr(39))[:200]}`" for l in lines)
        return {"answer": f"Here are the first lines of **{_name(d)}, page {page}** [S1]:\n{body}", "sources": src, "mode": "docs-extract"}
    return None


def _ai_help_answer(message: str, history: list[dict], docs: list[dict]) -> str:
    ranked = bm25.rank(_correct(message), _INDEX)[:4]
    guide = "\n\n".join(f"{_INDEX[i].entry['title']}: {_INDEX[i].entry['a']}" for i, _ in ranked)
    state = "; ".join(f"{_name(d)} is {LABEL.get(d['status'], d['status'])}" for d in docs) or "no documents yet"
    return llm.generate(HELP_SYSTEM, f"Guide:\n{guide}\n\nUser's documents: {state}\n\nConversation:\n{_history_text(history)}\n\nQuestion: {message}", max_tokens=450)


def _companies_in(message: str, docs: list[dict]) -> list[dict]:
    m = message.lower()
    return [d for d in docs if d.get("company") and d["company"].lower() in m]


def reply(message: str, session_id: int | None = None, tab: str | None = None, history: list[dict] | None = None,
          doc_ids: list[int] | None = None) -> dict:
    message = (message or "").strip()
    history = [h for h in (history or []) if isinstance(h, dict)][-6:]
    base = {"suggestions": DEFAULT_CHIPS, "action": None, "matched": None, "sources": [], "mode": "fallback"}
    if not message:
        return {**base, "answer": "Type a question and I'll help."}
    all_docs = document_agent.list_for_session(session_id) if session_id else []

    st = _state_answer(message, all_docs)
    if st:
        return {**base, **st, "mode": "live"}
    if _HERE_RE.search(message) and tab in TAB_HELP:
        return {**base, "answer": TAB_HELP[tab], "suggestions": DEFAULT_CHIPS[:3], "matched": "tab", "mode": "guide"}

    indexed = [d for d in all_docs if d["status"] == "indexed"]
    scope = [d for d in indexed if not doc_ids or d["id"] in doc_ids]
    entry, kb_score, kb_cov = _kb_match(message)
    kb_ok = entry is not None and kb_score >= 1.2 and kb_cov >= 0.5

    pm = _PAGE_RE.search(message)
    if pm and scope and not (kb_ok and kb_score >= 6.0):
        out = _page_answer(int(pm.group(1)), _companies_in(message, scope) or scope, message)
        if out:
            return {**base, **out, "suggestions": ["Which company is this from?" if len(scope) > 1 else "How do I search?", "How do I run the evaluation?"]}

    if scope:
        out = _analysis_answer(message, _companies_in(message, scope) or scope)
        if out:
            return {**base, **out, "mode": "analysis", "suggestions": ["What are the red flags?", "What is the debt to equity?", "How are the numbers checked?"],
                    "action": {"label": "Open Analysis", "tab": "analysis"}}

    ev, results = 0.0, []
    if scope:
        mentioned = _companies_in(message, scope)
        query = _search_query(message, history)
        results = store.search(query, [d["id"] for d in (mentioned or scope)], 6)
        ev = _evidence(query, results)

    use_docs = ev >= 0.5 and not (kb_ok and kb_cov >= ev)
    if use_docs:
        out = _answer_from_documents(message, history, results)
        pg = out["sources"][0]["page"] if out["sources"] else None
        chips = ([f"Summarize page {pg}"] if pg else []) + ["How do I search?"]
        return {**base, **out, "suggestions": chips}

    if kb_ok:
        return {**base, "answer": entry["a"], "suggestions": entry["s"], "action": entry.get("action"), "matched": entry["id"], "mode": "guide"}

    if llm.enabled():
        try:
            return {**base, "answer": _ai_help_answer(message, history, all_docs), "mode": "ai-help"}
        except llm.LLMError:
            pass

    ranked = bm25.rank(_correct(message), _INDEX)
    guesses = [_INDEX[i].entry["title"] for i, sc in ranked[:3] if sc > 0.4]
    text = "I couldn't match that to the app guide or to your documents."
    if indexed:
        text += " If it is about a report, try words that are printed in it (for example \"borrowings\" or \"revenue from operations\")."
    else:
        text += " Upload and index a report first, then I can answer questions about its contents."
    if guesses:
        text += "\n\nDid you mean one of these?\n" + "\n".join(f"- {g}" for g in guesses)
    return {**base, "answer": text}
