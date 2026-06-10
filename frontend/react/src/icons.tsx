// Inline stroke icons (Feather/Lucide-style, currentColor) — no emoji, tintable via CSS color.
// Entity-type icons give the knowledge graph meaningful, on-brand glyphs.
import type { ReactNode, SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement> & { size?: number };

function Svg({ size = 18, children, ...rest }: IconProps & { children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...rest}
    >
      {children}
    </svg>
  );
}

/* ── nav / actions ─────────────────────────────────────── */
export const IconChat = (p: IconProps) => (
  <Svg {...p}><path d="M21 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2z" /></Svg>
);
export const IconDocs = (p: IconProps) => (
  <Svg {...p}>
    <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" />
    <path d="M14 3v6h6M8 13h8M8 17h6" />
  </Svg>
);
export const IconGraph = (p: IconProps) => (
  <Svg {...p}>
    <circle cx="6" cy="12" r="2.6" /><circle cx="18" cy="6" r="2.6" /><circle cx="18" cy="18" r="2.6" />
    <path d="M8.4 10.8 15.6 7.2M8.4 13.2l7.2 3.6" />
  </Svg>
);
export const IconSearch = (p: IconProps) => (
  <Svg {...p}><circle cx="11" cy="11" r="7" /><path d="m21 21-4.3-4.3" /></Svg>
);
export const IconPlus = (p: IconProps) => (<Svg {...p}><path d="M12 5v14M5 12h14" /></Svg>);
export const IconArrowUp = (p: IconProps) => (<Svg {...p}><path d="M12 19V5M6 11l6-6 6 6" /></Svg>);
export const IconPaperclip = (p: IconProps) => (
  <Svg {...p}><path d="m21 11.5-8.8 8.8a5.5 5.5 0 0 1-7.8-7.8l8.9-8.8a3.7 3.7 0 0 1 5.2 5.2l-8.9 8.8a1.8 1.8 0 0 1-2.6-2.6l8.2-8.1" /></Svg>
);
export const IconUpload = (p: IconProps) => (
  <Svg {...p}><path d="M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3M12 3v13M7 8l5-5 5 5" /></Svg>
);
export const IconClose = (p: IconProps) => (<Svg {...p}><path d="M18 6 6 18M6 6l12 12" /></Svg>);
export const IconRefresh = (p: IconProps) => (
  <Svg {...p}><path d="M21 12a9 9 0 1 1-2.6-6.4M21 4v5h-5" /></Svg>
);
export const IconSliders = (p: IconProps) => (
  <Svg {...p}><path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6" /></Svg>
);
export const IconCheck = (p: IconProps) => (<Svg {...p}><path d="M20 6 9 17l-5-5" /></Svg>);
export const IconCheckCircle = (p: IconProps) => (
  <Svg {...p}><circle cx="12" cy="12" r="9" /><path d="m8.5 12 2.4 2.4 4.6-4.8" /></Svg>
);
export const IconAlert = (p: IconProps) => (
  <Svg {...p}><path d="M10.3 3.7 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.7a2 2 0 0 0-3.4 0z" /><path d="M12 9v4M12 17h.01" /></Svg>
);
export const IconInfo = (p: IconProps) => (
  <Svg {...p}><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 8h.01" /></Svg>
);
export const IconSparkle = (p: IconProps) => (
  <Svg {...p}><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" /></Svg>
);
export const IconLayoutPanel = (p: IconProps) => (
  <Svg {...p}><rect x="3" y="3" width="18" height="18" rx="2.5" /><path d="M14 3v18" /></Svg>
);
export const IconChevron = (p: IconProps) => (<Svg {...p}><path d="m6 9 6 6 6-6" /></Svg>);
export const IconShield = (p: IconProps) => (
  <Svg {...p}><path d="M12 3l7 3v5c0 4.6-3 8.4-7 10-4-1.6-7-5.4-7-10V6z" /><path d="m9 12 2 2 4-4" /></Svg>
);

/* ── entity-type glyphs (knowledge graph) ──────────────── */
const IconField = (p: IconProps) => (
  <Svg {...p}><path d="M12 3 3 7.5 12 12l9-4.5z" /><path d="M3 12.5 12 17l9-4.5M3 17l9 4.5 9-4.5" /></Svg>
);
export const IconWell = (p: IconProps) => (
  <Svg {...p}><path d="M12 3s6 5.6 6 10.2a6 6 0 0 1-12 0C6 8.6 12 3 12 3z" /></Svg>
);
const IconLayers = (p: IconProps) => (
  <Svg {...p}><path d="M4 8h16M4 12h16M4 16h16M4 8l8-3 8 3M4 16l8 3 8-3" /></Svg>
);
const IconHorizon = (p: IconProps) => (<Svg {...p}><path d="M3 8h18M3 12h18M3 16h18" /></Svg>);
const IconReservoir = (p: IconProps) => (
  <Svg {...p}><path d="M12 4s5 4.6 5 8.5a5 5 0 0 1-10 0C7 8.6 12 4 12 4z" /><path d="M9.5 13a2.5 2.5 0 0 0 2.5 2.5" /></Svg>
);
const IconMountain = (p: IconProps) => (
  <Svg {...p}><path d="m3 20 6-10 3.5 5L15 11l6 9z" /></Svg>
);
const IconHash = (p: IconProps) => (<Svg {...p}><path d="M4 9h16M4 15h16M10 4 8 20M16 4l-2 16" /></Svg>);
const IconFlask = (p: IconProps) => (
  <Svg {...p}><path d="M9 3h6M10 3v6.5L5.3 17a2 2 0 0 0 1.7 3h10a2 2 0 0 0 1.7-3L14 9.5V3" /><path d="M7.5 15h9" /></Svg>
);
const IconMapPin = (p: IconProps) => (
  <Svg {...p}><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0z" /><circle cx="12" cy="10" r="2.6" /></Svg>
);
const IconBuilding = (p: IconProps) => (
  <Svg {...p}><rect x="5" y="3" width="14" height="18" rx="1.5" /><path d="M9 21v-4h6v4M9 7h.01M12 7h.01M15 7h.01M9 11h.01M12 11h.01M15 11h.01" /></Svg>
);
const IconTag = (p: IconProps) => (
  <Svg {...p}><path d="M20.6 13.4 12 22l-8-8V4h10l6.6 6.6a2 2 0 0 1 0 2.8z" /><circle cx="8" cy="8" r="1.4" /></Svg>
);
const IconCalendar = (p: IconProps) => (
  <Svg {...p}><rect x="3" y="4.5" width="18" height="16.5" rx="2" /><path d="M16 2.5v4M8 2.5v4M3 10h18" /></Svg>
);

const ENTITY_ICON: Record<string, (p: IconProps) => ReactNode> = {
  field: IconField,
  well: IconWell,
  formation: IconLayers,
  suite: IconLayers,
  horizon: IconHorizon,
  reservoir: IconReservoir,
  lithology: IconMountain,
  parameter: IconHash,
  method: IconFlask,
  location: IconMapPin,
  organization: IconBuilding,
  concept: IconTag,
  date: IconCalendar,
  unknown: IconTag,
};

export function EntityIcon({ type, size = 15 }: { type: string; size?: number }) {
  const C = ENTITY_ICON[type] ?? ENTITY_ICON.unknown;
  return <>{C({ size })}</>;
}
