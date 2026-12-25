// Thin wrapper around fetch/XHR. Every call returns parsed JSON (or text) or throws an Error with a readable message.
const OFFLINE = "Cannot reach the server. Is `python run.py` still running?";

async function request(method, path, { json, params, text } = {}) {
  let url = "/api" + path;
  if (params) url += "?" + new URLSearchParams(params).toString();
  const options = { method, headers: {} };
  if (json !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(json);
  }
  let res;
  try {
    res = await fetch(url, options);
  } catch {
    throw new Error(OFFLINE);
  }
  if (text && res.ok) return res.text();
  let data = null;
  try {
    data = await res.json();
  } catch {
    /* empty body */
  }
  if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
  return data;
}

// XMLHttpRequest (not fetch) so the browser can report upload progress.
function upload(sessionId, file, company, fiscalYear, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/sessions/${sessionId}/documents`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      let data = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        /* not JSON */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error((data && data.error) || `Upload failed (${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error(OFFLINE));
    const form = new FormData();
    form.append("file", file);
    form.append("company", company);
    form.append("fiscal_year", fiscalYear);
    xhr.send(form);
  });
}

export const api = {
  health: () => request("GET", "/health"),
  listSessions: () => request("GET", "/sessions"),
  createSession: (name) => request("POST", "/sessions", { json: { name } }),
  renameSession: (id, name) => request("PATCH", `/sessions/${id}`, { json: { name } }),
  deleteSession: (id) => request("DELETE", `/sessions/${id}`),
  listDocuments: (sessionId) => request("GET", `/sessions/${sessionId}/documents`),
  uploadDocument: upload,
  deleteDocument: (id) => request("DELETE", `/documents/${id}`),
  search: (q, docIds, topK) => request("GET", "/search", { params: { q, doc_ids: docIds.join(","), top_k: topK } }),
  getPage: (docId, page) => request("GET", `/documents/${docId}/pages/${page}`),
  helpChat: (message, sessionId, tab, history, docIds) =>
    request("POST", "/help/chat", { json: { message, session_id: sessionId, tab, history, doc_ids: docIds } }),
  getAnalysis: (id) => request("GET", `/documents/${id}/analysis`),
  reanalyze: (id) => request("POST", `/documents/${id}/reanalyze`),
  truthTemplate: (ids) => request("GET", "/evaluation/truth-template", { params: { doc_ids: ids.join(",") } }),
  runEvaluation: (body) => request("POST", "/evaluation/run", { json: body }),
  researchAsk: (sessionId, message, docIds) => request("POST", "/research/ask", { json: { session_id: sessionId, message, doc_ids: docIds } }),
  researchHistory: (sessionId) => request("GET", `/sessions/${sessionId}/research`),
  researchClear: (sessionId) => request("DELETE", `/sessions/${sessionId}/research`),
  benchmark: (sessionId) => request("GET", `/sessions/${sessionId}/benchmark`),
  compare: (docIds, focus) => request("POST", "/compare", { json: { doc_ids: docIds, focus } }),
  createReport: (sessionId, body) => request("POST", `/sessions/${sessionId}/reports`, { json: body }),
  listReports: (sessionId) => request("GET", `/sessions/${sessionId}/reports`),
  getReport: (id) => request("GET", `/reports/${id}`),
  deleteReport: (id) => request("DELETE", `/reports/${id}`),
  reportDownloadUrl: (id, format) => `/api/reports/${id}/download?format=${format}`,
  e2eValidate: (docIds) => request("POST", "/e2e/validate", { json: { doc_ids: docIds } }),
  agentHealth: () => request("GET", "/agents/health"),
  evaluationReportHtml: (body) => request("POST", "/evaluation/report", { json: body, text: true }),
};
