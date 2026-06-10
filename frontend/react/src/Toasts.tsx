// Unobtrusive RU toasts — bottom-right stack, auto-dismiss.
import { useCallback, useRef, useState } from "react";
import { IconCheckCircle, IconClose, IconInfo } from "./icons";

export type ToastKind = "ok" | "error" | "info";
export type ToastFn = (message: string, kind?: ToastKind) => void;

interface Toast { id: number; message: string; kind: ToastKind; }

export function useToasts(): { toasts: Toast[]; toast: ToastFn; dismiss: (id: number) => void } {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const seq = useRef(0);

  const dismiss = useCallback((id: number) => {
    setToasts((t) => t.filter((x) => x.id !== id));
  }, []);

  const toast = useCallback<ToastFn>((message, kind = "info") => {
    const id = ++seq.current;
    setToasts((t) => [...t.slice(-3), { id, message, kind }]); // keep the stack short
    window.setTimeout(() => dismiss(id), 4500);
  }, [dismiss]);

  return { toasts, toast, dismiss };
}

export function ToastStack({ toasts, dismiss }: { toasts: Toast[]; dismiss: (id: number) => void }) {
  return (
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`} onClick={() => dismiss(t.id)} role="status">
          <span className="t-ic">
            {t.kind === "ok" ? <IconCheckCircle size={16} /> : t.kind === "error" ? <IconClose size={16} /> : <IconInfo size={16} />}
          </span>
          {t.message}
        </div>
      ))}
    </div>
  );
}
