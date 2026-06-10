// Документы: dropzone → upload → live job progress (poll 1s) → document table.
import { useEffect, useRef, useState } from "react";
import type { DocumentInfo, JobStage } from "./api";
import { getJob, listDocuments, uploadDocument } from "./api";
import { STAGE_RU, StatusChip, errMsg, formatBytes } from "./ui";
import type { ToastFn } from "./Toasts";

interface UploadItem {
  jobId: string;
  docId: string;
  filename: string;
  stage: JobStage;
  progress: number; // 0..1
  error: string | null;
}

const TERMINAL: JobStage[] = ["done", "failed"];

export function DocumentsView(props: { toast: ToastFn }) {
  const { toast } = props;
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [docsError, setDocsError] = useState(false);
  const [uploads, setUploads] = useState<UploadItem[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const announced = useRef(new Set<string>()); // jobIds we already toasted about

  async function refresh() {
    try {
      setDocs(await listDocuments());
      setDocsError(false);
    } catch {
      setDocsError(true);
    }
  }
  useEffect(() => { refresh(); }, []);

  async function onFiles(files: FileList | File[] | null) {
    if (!files) return;
    for (const f of Array.from(files)) {
      try {
        const r = await uploadDocument(f);
        if (r.deduplicated) {
          toast(`«${f.name}» уже загружен ранее`, "info");
          refresh();
          continue;
        }
        setUploads((u) => [
          { jobId: r.job_id, docId: r.doc_id, filename: f.name, stage: "queued", progress: 0, error: null },
          ...u,
        ]);
        refresh();
      } catch (e) {
        toast(`Не удалось загрузить «${f.name}»: ${errMsg(e)}`, "error");
      }
    }
  }

  // poll active jobs every 1s; stop when all terminal (effect re-keys on stage changes)
  const activeKey = uploads
    .filter((u) => !TERMINAL.includes(u.stage))
    .map((u) => u.jobId)
    .join(",");
  useEffect(() => {
    if (!activeKey) return;
    const jobIds = activeKey.split(",");
    let cancelled = false;
    const tick = async () => {
      for (const jobId of jobIds) {
        try {
          const j = await getJob(jobId);
          if (cancelled) return;
          setUploads((prev) =>
            prev.map((p) =>
              p.jobId === jobId
                ? { ...p, stage: j.stage, progress: j.progress ?? p.progress, error: j.error ?? null }
                : p,
            ),
          );
          if (TERMINAL.includes(j.stage) && !announced.current.has(jobId)) {
            announced.current.add(jobId);
            const u = uploads.find((x) => x.jobId === jobId);
            const name = u?.filename ?? j.doc_id;
            if (j.stage === "done") toast(`«${name}» проиндексирован`, "ok");
            else toast(`Обработка «${name}» завершилась ошибкой${j.error ? `: ${j.error}` : ""}`, "error");
            refresh();
          }
        } catch { /* временный сбой бэкенда — продолжаем опрос */ }
      }
    };
    const t = setInterval(tick, 1000);
    tick();
    return () => { cancelled = true; clearInterval(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey]);

  return (
    <>
      <h1 className="view-title">Документы</h1>
      <p className="view-sub">Загрузите PDF, DOCX, изображение или DjVu — обработка идёт локально, данные не покидают периметр.</p>

      <div
        className={`dropzone ${dragOver ? "over" : ""}`}
        onClick={() => fileInput.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => { e.preventDefault(); setDragOver(false); onFiles(e.dataTransfer.files); }}
      >
        <span className="dz-icon">⬆</span>
        Перетащите файлы сюда или <span style={{ color: "var(--accent-text)" }}>выберите</span>
        <div className="small" style={{ marginTop: 6, color: "var(--faint)" }}>PDF · DOCX · PNG · JPEG · TIFF · BMP · WebP · DjVu</div>
        <input
          ref={fileInput}
          type="file"
          multiple
          accept=".pdf,.docx,.doc,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.djvu,.djv"
          style={{ display: "none" }}
          onChange={(e) => { onFiles(e.target.files); e.target.value = ""; }}
        />
      </div>

      {uploads.length > 0 && (
        <div style={{ marginTop: 16 }}>
          {uploads.map((u) => (
            <UploadCard key={u.jobId} u={u} />
          ))}
        </div>
      )}

      <div style={{ marginTop: 30 }}>
        <div className="sources-title" style={{ display: "flex", alignItems: "center", gap: 10 }}>
          Загруженные документы
          <button className="btn" style={{ padding: "3px 10px", fontSize: 11.5 }} onClick={refresh}>Обновить</button>
        </div>
        {docsError && <div className="empty-state">Бэкенд недоступен — не удалось получить список документов.</div>}
        {!docsError && docs.length === 0 && <div className="empty-state">Документов пока нет. Загрузите первый файл выше.</div>}
        {docs.length > 0 && (
          <table className="doc-table fadeup">
            <thead>
              <tr>
                <th>Файл</th>
                <th style={{ width: 70 }}>Стр.</th>
                <th style={{ width: 90 }}>Размер</th>
                <th style={{ width: 170 }}>Статус</th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.doc_id}>
                  <td title={d.doc_id}>{d.filename}</td>
                  <td className="num">{d.page_count || "—"}</td>
                  <td className="num">{formatBytes(d.file_size_bytes)}</td>
                  <td><StatusChip status={d.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}

function UploadCard({ u }: { u: UploadItem }) {
  const failed = u.stage === "failed";
  const done = u.stage === "done";
  const pct = done ? 100 : Math.round(Math.min(1, Math.max(0, u.progress)) * 100);
  return (
    <div className="card upload-item fadeup">
      <div className="upload-row">
        {!done && !failed && <span className="spinner" />}
        {done && <span style={{ color: "var(--ok)" }}>✓</span>}
        {failed && <span style={{ color: "var(--bad)" }}>✕</span>}
        <span className="upload-name" title={u.docId}>{u.filename}</span>
        <span className="upload-stage">
          {STAGE_RU[u.stage] ?? u.stage} · {pct}%
        </span>
      </div>
      <div className={`progress ${failed ? "failed" : done ? "done" : ""}`}>
        <i style={{ width: `${Math.max(pct, 3)}%` }} />
      </div>
      {failed && u.error && <div className="small" style={{ color: "var(--bad)", marginTop: 8 }}>{u.error}</div>}
    </div>
  );
}
