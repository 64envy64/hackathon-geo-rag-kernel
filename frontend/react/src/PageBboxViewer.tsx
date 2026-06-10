import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { BBox } from "./api";
import { pageImageUrl } from "./api";

/** Isolated hero component: renders a rendered page image and overlays bbox region(s),
 *  scaled from rendered-image pixel space to the displayed size. The primary box is
 *  emphasized; coordinates are LOCAL (never the model's output).
 *  If the page image 404s (e.g. docx without a render), the `fallback` node is shown. */
export function PageBboxViewer(props: {
  docId: string;
  page: number;
  bbox?: BBox | null;
  bboxes?: BBox[];
  fallback?: ReactNode;
}) {
  const { docId, page, bbox, bboxes, fallback } = props;
  const imgRef = useRef<HTMLImageElement>(null);
  const [scale, setScale] = useState(1);
  const [error, setError] = useState(false);

  const recompute = () => {
    const img = imgRef.current;
    if (img && img.naturalWidth) setScale(img.clientWidth / img.naturalWidth);
  };
  useLayoutEffect(() => {
    window.addEventListener("resize", recompute);
    return () => window.removeEventListener("resize", recompute);
  }, []);
  // recompute on page change too (defensive: a cached image may not refire onLoad)
  useLayoutEffect(() => { recompute(); setError(false); }, [docId, page]);

  const boxes = bboxes && bboxes.length ? bboxes : bbox ? [bbox] : [];
  const primaryKey = bbox ? keyOf(bbox) : null;
  const img = imgRef.current;

  if (error) {
    return fallback != null
      ? <>{fallback}</>
      : <div className="evidence-noimg">Изображение страницы недоступно.</div>;
  }

  return (
    <div style={{ position: "relative", display: "inline-block", maxWidth: "100%" }}>
      <img
        ref={imgRef}
        src={pageImageUrl(docId, page)}
        alt={`${docId} стр.${page}`}
        onLoad={() => { recompute(); setError(false); }}
        onError={() => setError(true)}
        style={{
          display: "block", maxWidth: "100%",
          border: "1px solid var(--line)", borderRadius: 12, boxShadow: "var(--sh-1)",
        }}
      />
      {boxes.map((b, i) => {
        const isPrimary = primaryKey != null && keyOf(b) === primaryKey;
        // pixel-space by default; defensively rescale a normalized (0-1000) bbox if one ever leaks
        const norm = b.coord_space === "norm_1000";
        const sx = norm && img ? img.clientWidth / 1000 : scale;
        const sy = norm && img ? img.clientHeight / 1000 : scale;
        return (
          <div
            key={i}
            style={{
              position: "absolute",
              left: b.x0 * sx,
              top: b.y0 * sy,
              width: Math.max(2, (b.x1 - b.x0) * sx),
              height: Math.max(2, (b.y1 - b.y0) * sy),
              border: `2px solid ${isPrimary ? "#3b5bdb" : "rgba(59,91,219,0.45)"}`,
              background: isPrimary ? "rgba(59,91,219,0.16)" : "rgba(59,91,219,0.07)",
              borderRadius: 4,
              boxShadow: isPrimary ? "0 0 0 4px rgba(59,91,219,0.12)" : "none",
              pointerEvents: "none",
              transition: "all 200ms ease",
            }}
          />
        );
      })}
    </div>
  );
}

const keyOf = (b: BBox) => `${b.x0},${b.y0},${b.x1},${b.y1}`;
