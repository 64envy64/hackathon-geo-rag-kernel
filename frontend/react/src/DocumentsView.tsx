// Документы: dropzone → upload → live job progress (poll 1s) → таблица документов.
import { useEffect, useRef, useState } from "react";
import type { DocumentInfo, JobStage } from "./api";
import { getJob, listDocuments, uploadDocument } from "./api";
import { IconCheck, IconClose, IconDocs, IconRefresh, IconUpload } from "./icons";
import { STAGE_RU, StatusChip, errMsg, formatBytes } from "./ui";
import type { ToastFn } from "./Toasts";

interface UploadItem {
  jobId: string; docId: string; filename: string;
  stage: JobStage; progress: number; error: string | null;
}

const TERMINAL: JobStage[] = ["done", "failed"];

export function DocumentsView(props: { toast: ToastFn }) {
  const { toast } = props;
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [docsError, setDocsError] = useState(false);
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const announced = useRef(new Set<string>());

  async function refresh() {
    try { setDocs(await listDocuments()); setDocsError(false); }
    catch { setDocsError(true); }
  }
  useEffect(() => { refresh(); }, []);

  async function onFiles(files: FileList | File[] | null) {
    if (!files) return;
    for (const f of Array.from(files)) {
      try {
        const r = await uploadDocument(f);
        if (r.deduplicated) { toast(`«${f.name}» уже загружен ранее`, "info"); refresh(); continue; }
        setUploads((u) => [{ jobId: r.job_id, docId: r.doc_id, filename: f.name, stage: "queued", progress: 0, error: null }, ...u]);
        refresh();
      } catch (e) { toast(`Не удалось загрузить «${f.name}»: ${errMsg(e)}`, "error"); }
    }
  }

  const activeKey = uploads.filter((u) => !TERMINAL.includes(u.stage)).map((u) => u.jobId).join(",");
  useEffect(() => {
    if (!activeKey) return;
    const jobIds = activeKey.split(",");
    let cancelled = false;
    const tick = async () => {
      for (const jobId of jobIds) {
        try {
          const j = await getJob(jobId);
          if (cancelled) return;
          setUploads((prev) => prev.map((p) => (p.jobId === jobId
            ? { ...p, stage: j.stage, progress: j.progress ?? p.progress, error: j.error ?? null } : p)));
          if (TERMINAL.includes(j.stage) && !announced.current.has(jobId)) {
            announced.current.add(jobId);
            const u = uploads.find((x) => x.jobId === jobId);
            const name = u?.filename ?? j.doc_id;
            if (j.stage === "done") toast(`«${name}» проиндексирован`, "ok");
            else toast(`Обработка «${name}» завершилась ошибкой${j.error ? `: ${j.error}` : ""}`, "error");
            refresh();
          }
        } catch { /* временный сбой — продолжаем опрос */ }
      }
    };
    const t = setInterval(tick, 1000);
    tick();
    return () => { cancelled = true; clearInterval(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey]);

  return (
    <div className="page">
      <div className="page-head">
        <h1 className="page-title">Документы</h1>
        <p className="page-sub">Загрузите PDF, DOCX, изображение или DjVu — обработка идёт локально на open-weight моделях, данные не покидают периметр.</p>
      </div>

      <div
        className={`dropzone ${dragOver ? "over" : ""}`}
        onClick={() => fileInput.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => { e.preventDefault(); setDragOver(false); onFiles(e.dataTransfer.files); }}
      >
        <div className="dz-ic"><IconUpload size={26} /></div>
        Перетащите файлы сюда или <b style={{ color: "var(--accent-text)" }}>выберите</b>
        <div className="dz-formats">PDF · DOCX · PNG · JPEG · TIFF · BMP · WebP · DjVu</div>
        <input
          ref={fileInput} type="file" multiple
          accept=".pdf,.docx,.doc,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.djvu,.djv"
          style={{ display: "none" }}
          onChange={(e) => { onFiles(e.target.files); e.target.value = ""; }}
        />
      </div>

      {uploads.length > 0 && (
        <div style={{ marginTop: 14 }}>
          {uploads.map((u) => <UploadCard key={u.jobId} u={u} />)}
        </div>
      )}

      <div style={{ marginTop: 28 }}>
        <div className="row" style={{ marginBottom: 12 }}>
          <span className="sources-title" style={{ margin: 0 }}>Загруженные документы</span>
          <span className="spacer" />
          <button className="btn btn-ghost" onClick={refresh}><IconRefresh size={15} /> Обновить</button>
        </div>
        {docsError && <div className="empty">Бэкенд недоступен — не удалось получить список документов.</div>}
        {!docsError && docs.length === 0 && <div className="empty">Документов пока нет. Загрузите первый файл выше.</div>}
        {docs.length > 0 && (
          <div className="card fadeup" style={{ padding: "6px 6px" }}>
            <table className="doc-table">
              <thead>
                <tr>
                  <th>Файл</th>
                  <th style={{ width: 70 }}>Стр.</th>
                  <th style={{ width: 90 }}>Размер</th>
                  <th style={{ width: 180 }}>Статус</th>
                </tr>
              </thead>
              <tbody>
                {docs.map((d) => (
                  <tr key={d.doc_id}>
                    <td title={d.doc_id}>
                      <span className="doc-name">
                        <span className="glyph"><IconDocs size={16} /></span>
                        {d.filename}
                      </span>
                    </td>
                    <td className="num">{d.page_count || "—"}</td>
                    <td className="num">{formatBytes(d.file_size_bytes)}</td>
                    <td><StatusChip status={d.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function UploadCard({ u }: { u: UploadItem }) {
  const failed = u.stage === "failed";
  const done = u.stage === "done";
  const pct = done ? 100 : Math.round(Math.min(1, Math.max(0, u.progress)) * 100);
  return (
    <div className="card upload fadeup">
      <div className="upload-row">
        {!done && !failed && <span className="spinner" />}
        {done && <span style={{ color: "var(--ok)", display: "grid", placeItems: "center" }}><IconCheck size={16} /></span>}
        {failed && <span style={{ color: "var(--bad)", display: "grid", placeItems: "center" }}><IconClose size={16} /></span>}
        <span className="upload-name" title={u.docId}>{u.filename}</span>
        <span className="upload-stage">{STAGE_RU[u.stage] ?? u.stage} · {pct}%</span>
      </div>
      <div className={`progress ${failed ? "failed" : done ? "done" : ""}`}>
        <i style={{ width: `${Math.max(pct, 3)}%` }} />
      </div>
      {failed && u.error && <div className="small" style={{ color: "var(--bad)", marginTop: 8 }}>{u.error}</div>}
    </div>
  );
}
