import { useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import type { BBox } from "./api";
import { pageImageUrl } from "./api";

/** Isolated hero component: renders a rendered page image and overlays bbox region(s),
 *  scaled from rendered-image pixel space to the displayed size. The primary box is
 *  emphasized; coordinates are LOCAL (never the model's output). */
export function PageBboxViewer(props: {
  docId: string;
  page: number;
  bbox?: BBox | null;
  bboxes?: BBox[];
}) {
  const { docId, page, bbox, bboxes } = props;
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
  useLayoutEffect(() => { recompute(); }, [docId, page]);

  const boxes = bboxes && bboxes.length ? bboxes : bbox ? [bbox] : [];
  const primaryKey = bbox ? keyOf(bbox) : null;
  const img = imgRef.current;

  if (error) return <div style={empty}>Страница ещё не отрендерена (RENDER_MAX_PAGES?).</div>;

  return (
    <div style={{ position: "relative", display: "inline-block" }}>
      <img
        ref={imgRef}
        src={pageImageUrl(docId, page)}
        alt={`${docId} стр.${page}`}
        onLoad={() => { recompute(); setError(false); }}
        onError={() => setError(true)}
        style={{ display: "block", maxWidth: "100%", border: "1px solid #2a313c", borderRadius: 6 }}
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
              border: `2px solid ${isPrimary ? "#4ea1ff" : "#f1c40f"}`,
              background: isPrimary ? "rgba(78,161,255,.28)" : "rgba(241,196,15,.18)",
              borderRadius: 3,
              pointerEvents: "none",
            }}
          />
        );
      })}
    </div>
  );
}

const keyOf = (b: BBox) => `${b.x0},${b.y0},${b.x1},${b.y1}`;
const empty: CSSProperties = { color: "#9aa6b2", padding: 24 };
