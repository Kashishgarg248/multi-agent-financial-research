import { useRef, useState } from "react";
import { api } from "../api.js";
import { fmtSize } from "../util.js";
import Icon, { Spinner } from "./Icons.jsx";

export default function UploadZone({ sessionId, onUploaded, notify }) {
  const [file, setFile] = useState(null);
  const [company, setCompany] = useState("");
  const [year, setYear] = useState("");
  const [drag, setDrag] = useState(false);
  const [uploading, setUploading] = useState(null);   // { name, pct } while the file is being sent
  const input = useRef(null);

  function pick(f) {
    if (!f) return;
    if (!/\.pdf$/i.test(f.name)) return notify("error", "Only PDF files are supported.");
    setFile(f);
  }

  async function submit(e) {
    e.preventDefault();
    if (!file) return notify("error", "Choose a PDF first.");
    if (!company.trim()) return notify("error", "Enter the company name.");
    setUploading({ name: file.name, pct: 0 });
    try {
      await api.uploadDocument(sessionId, file, company.trim(), year.trim(), (pct) => setUploading({ name: file.name, pct }));
      notify("success", `${file.name} uploaded. The parser has started.`);
      setFile(null);
      setCompany("");
      setYear("");
      if (input.current) input.current.value = "";
      onUploaded();
    } catch (err) {
      notify("error", err.message);
    } finally {
      setUploading(null);
    }
  }

  return (
    <section className="card">
      <h3>Upload a financial document</h3>
      <form onSubmit={submit}>
        <div
          className={`dropzone ${drag ? "drag" : ""} ${file ? "has-file" : ""}`}
          role="button" tabIndex={0}
          onClick={() => input.current && input.current.click()}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current.click()}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files[0]); }}
        >
          <Icon name={file ? "file" : "upload"} size={28} />
          {file ? (
            <div><strong>{file.name}</strong><small>{fmtSize(file.size)} · click to change</small></div>
          ) : (
            <div><strong>Drop a PDF here, or click to browse</strong><small>Annual reports and filings · text-based PDFs up to 50 MB</small></div>
          )}
          <input ref={input} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => pick(e.target.files[0])} />
        </div>

        <div className="upload-fields">
          <label className="field grow"><span>Company</span>
            <input value={company} onChange={(e) => setCompany(e.target.value)} placeholder="e.g. Infosys" /></label>
          <label className="field narrow"><span>Fiscal year</span>
            <input value={year} onChange={(e) => setYear(e.target.value)} placeholder="FY2026" /></label>
          <button className="primary" type="submit" disabled={!!uploading}>
            {uploading ? <><Spinner small /> Uploading...</> : <><Icon name="upload" size={16} /> Upload and index</>}
          </button>
        </div>
      </form>

      {uploading && (
        <div className="loading-card" role="status">
          <Spinner />
          <div className="grow">
            <strong>{uploading.pct < 100 ? `Uploading ${uploading.name}` : "Upload complete. Starting the parser..."}</strong>
            <div className="bar"><div className={uploading.pct < 100 ? "bar-fill" : "bar-fill indeterminate"} style={{ width: `${uploading.pct}%` }} /></div>
          </div>
          <b>{uploading.pct}%</b>
        </div>
      )}
    </section>
  );
}
