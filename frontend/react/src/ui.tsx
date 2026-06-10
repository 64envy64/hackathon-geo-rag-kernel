// Shared UI atoms: RU labels, status chips, grounding badges, formatters. No emoji — SVG glyphs.
import type { DocStatus, GroundingStatus, JobStage } from "./api";
import { IconAlert, IconCheckCircle, IconInfo } from "./icons";

/* ── RU dictionaries ───────────────────────────────────── */

export const STAGE_RU: Record<JobStage, string> = {
  queued: "В очереди",
  render: "Рендеринг страниц",
  ocr: "Распознавание (OCR)",
  layout: "Анализ разметки",
  chunk: "Сегментация",
  ner: "Извлечение сущностей",
  embed: "Векторизация",
  graph: "Построение графа",
  done: "Готово",
  failed: "Ошибка",
};

export const DOC_STATUS_RU: Record<DocStatus, { label: string; cls: string; hint: string }> = {
  uploaded: { label: "Загружен", cls: "", hint: "Файл получен, обработка ещё не началась" },
  processing: { label: "Обработка", cls: "warn", hint: "Идёт распознавание, разбор и индексация" },
  indexed: { label: "Готов к поиску", cls: "ok", hint: "Проиндексирован: доступен для поиска, ответов и цитирования" },
  failed: { label: "Ошибка", cls: "bad", hint: "Не удалось обработать — можно загрузить заново" },
};

export const GROUNDING_RU: Record<GroundingStatus, { label: string; cls: string }> = {
  grounded: { label: "Подтверждено источниками", cls: "ok" },
  partially_grounded: { label: "Частично подтверждено", cls: "warn" },
  insufficient_evidence: { label: "Недостаточно данных", cls: "bad" },
};

export const ENTITY_TYPE_RU: Record<string, string> = {
  field: "месторождение",
  well: "скважина",
  formation: "пласт",
  suite: "свита",
  horizon: "горизонт",
  reservoir: "залежь",
  lithology: "порода",
  parameter: "параметр",
  method: "метод",
  location: "регион",
  organization: "организация",
  concept: "термин",
  date: "дата",
  unknown: "прочее",
};

// tuned for a light surface (slightly deeper / more saturated than on dark)
export const ENTITY_COLORS: Record<string, string> = {
  field: "#e07b34",
  well: "#3b6ef0",
  formation: "#159268",
  suite: "#8b5cf6",
  horizon: "#0d9aac",
  reservoir: "#c98a1e",
  lithology: "#977a3f",
  parameter: "#d24b96",
  method: "#5478a8",
  location: "#0f9d80",
  organization: "#b06a3f",
  concept: "#737a86",
  date: "#7a6cd0",
  unknown: "#737a86",
};

export const PREDICATE_RU: Record<string, string> = {
  FIELD_CONTAINS_WELL: "содержит скважину",
  WELL_INTERSECTS_FORMATION: "вскрывает пласт",
  FORMATION_PART_OF_SUITE: "входит в свиту",
  HAS_PARAMETER: "имеет параметр",
  LOCATED_IN: "расположен в",
  CORE_STUDY_PERFORMED: "исследование керна",
  STUDIED_BY: "изучен методом",
  MENTIONS: "упоминается с",
};

export const entityColor = (t: string) => ENTITY_COLORS[t] ?? ENTITY_COLORS.unknown;
export const entityTypeRu = (t: string) => ENTITY_TYPE_RU[t] ?? t;
export const predicateRu = (p: string) => PREDICATE_RU[p] ?? p.toLowerCase().split("_").join(" ");

/* ── formatters ────────────────────────────────────────── */

export function formatBytes(n: number): string {
  if (!n || n <= 0) return "—";
  if (n < 1024) return `${n} Б`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} КБ`;
  return `${(n / 1024 / 1024).toFixed(1)} МБ`;
}

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/* ── atoms ─────────────────────────────────────────────── */

export function StatusChip({ status }: { status: DocStatus }) {
  const s = DOC_STATUS_RU[status] ?? { label: status, cls: "", hint: "" };
  return (
    <span className={`chip ${s.cls}`} title={s.hint}>
      {status === "processing" && <span className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} />}
      {status === "indexed" && <IconCheckCircle size={13} />}
      {status === "failed" && <IconAlert size={13} />}
      {s.label}
    </span>
  );
}

export function GroundingBadge({ status, score }: { status: GroundingStatus; score?: number }) {
  const g = GROUNDING_RU[status] ?? GROUNDING_RU.partially_grounded;
  const Ic = status === "grounded" ? IconCheckCircle : status === "insufficient_evidence" ? IconInfo : IconAlert;
  return (
    <span className={`ground ${g.cls}`} title={score != null ? `grounding score: ${score.toFixed(2)}` : undefined}>
      <Ic size={14} />
      {g.label}
    </span>
  );
}
