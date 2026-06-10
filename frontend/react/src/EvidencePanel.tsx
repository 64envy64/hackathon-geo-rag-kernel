// Right-side slide-over: page image + bbox highlight + exact quote.
// Degrades to a quote-only card when the page image is not rendered (e.g. docx).
import { useEffect, useState } from "react";
import type { EvidenceTarget } from "./api";
import { pageMeta } from "./api";
import { PageBboxViewer } from "./PageBboxViewer";

export function EvidencePanel(props: { target: EvidenceTarget | null; onClose: () => void }) {
  const { target, onClose } = props;
  // keep the last target while closing so the slide-out animation shows content
  const [last, setLast] = useState<EvidenceTarget | null>(null);
  const [rendered, setRendered] = useState<boolean | null>(null); // null = checking

  useEffect(() => {
    if (!target) return;
    setLast(target);
    setRendered(null);
    let alive = true;
    pageMeta(target.docId, target.page)
      .then((m) => { if (alive) setRendered(m.rendered !== false); })
      .catch(() => { if (alive) setRendered(false); }); // 404 (docx / not rendered) → quote-only
    return () => { alive = false; };
  }, [target]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const t = target ?? last;
  const open = target != null;

  return (
    <>
      <div className={`evidence-backdrop ${open ? "open" : ""}`} onClick={onClose} />
      <aside className={`evidence-panel ${open ? "open" : ""}`} aria-hidden={!open}>
        {t && (
          <>
            <div className="evidence-head">
              <span className="evidence-title" title={t.title}>{t.title}</span>
              <button className="evidence-close" onClick={onClose} aria-label="Закрыть">✕</button>
            </div>
            <div className="evidence-body">
              {rendered === null && (
                <div className="empty-state working">
                  <span className="spinner" style={{ marginRight: 8 }} />Загрузка страницы…
                </div>
              )}
              {rendered === true && (
                <PageBboxViewer
                  docId={t.docId}
                  page={t.page}
                  bbox={t.bbox}
                  bboxes={t.bboxes}
                  fallback={<NoImage />}
                />
              )}
              {rendered === false && <NoImage />}
              {t.quote && (
                <blockquote className="evidence-quote">
                  «{t.quote}»
                  <div className="muted small" style={{ marginTop: 6 }}>PDF стр. {t.page}</div>
                </blockquote>
              )}
              {!t.quote && rendered === false && (
                <div className="muted small" style={{ marginTop: 10 }}>PDF стр. {t.page}</div>
              )}
            </div>
          </>
        )}
      </aside>
    </>
  );
}

function NoImage() {
  return (
    <div className="evidence-noimg">
      Изображение страницы недоступно для этого формата —<br />показана точная цитата из источника.
    </div>
  );
}
