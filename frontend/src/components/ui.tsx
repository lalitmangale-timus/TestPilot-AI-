import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, AlertTriangle, CheckCircle2, CircleDashed, Info, Loader2, OctagonAlert, X, XCircle } from "lucide-react";
import { createContext, Fragment, useCallback, useContext, useEffect, useState, type ButtonHTMLAttributes, type InputHTMLAttributes,
  type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");

// ---- Buttons & inputs ----------------------------------------------------------------
type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost" | "danger"; size?: "sm" | "md"; loading?: boolean; icon?: ReactNode };
export function Button({ variant = "secondary", size = "md", loading, icon, className, children, disabled, ...rest }: BtnProps) {
  const base = "inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap";
  const sz = size === "sm" ? "h-8 px-2.5 text-[13px]" : "h-9 px-3.5 text-sm";
  const v = {
    primary: "bg-[var(--accent)] text-white hover:opacity-90",
    secondary: "border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-2)] text-[var(--text)]",
    ghost: "hover:bg-[var(--surface-2)] text-[var(--text)]",
    danger: "bg-red-600 text-white hover:bg-red-700",
  }[variant];
  return (
    <button className={cx(base, sz, v, className)} disabled={disabled || loading} {...rest}>
      {loading ? <Loader2 className="size-4 animate-spin" aria-hidden /> : icon}
      {children}
    </button>
  );
}

const widthOf = (c?: string) => (c && /(^|\s)w-/.test(c) ? "" : "w-full");
const fieldCls = "rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-sm text-[var(--text)] placeholder:text-[var(--muted)] focus:border-[var(--accent)] focus:outline-none";
export const Input = (p: InputHTMLAttributes<HTMLInputElement>) => <input {...p} className={cx(fieldCls, widthOf(p.className), "h-9", p.className)} />;
export const Textarea = (p: TextareaHTMLAttributes<HTMLTextAreaElement>) => <textarea {...p} className={cx(fieldCls, widthOf(p.className), "font-mono text-[13px]", p.className)} />;
export const Select = ({ children, ...p }: SelectHTMLAttributes<HTMLSelectElement>) => <select {...p} className={cx(fieldCls, widthOf(p.className), "h-9 pr-8", p.className)}>{children}</select>;

export function Field({ label, hint, children, htmlFor }: { label: string; hint?: ReactNode; children: ReactNode; htmlFor?: string }) {
  // Without htmlFor the control is wrapped in the <label>, so it is always programmatically labelled.
  return (
    <div className="space-y-1.5">
      {htmlFor ? (
        <><label htmlFor={htmlFor} className="block text-[13px] font-medium text-[var(--text)]">{label}</label>{children}</>
      ) : (
        <label className="block space-y-1.5"><span className="block text-[13px] font-medium text-[var(--text)]">{label}</span>{children}</label>
      )}
      {hint && <p className="text-xs text-[var(--muted)]">{hint}</p>}
    </div>
  );
}

export function Checkbox({ checked, onChange, label, id, description }: { checked: boolean; onChange: (v: boolean) => void; label: ReactNode; id: string; description?: ReactNode }) {
  return (
    <label htmlFor={id} className="flex cursor-pointer items-start gap-2.5 text-sm">
      <input id={id} type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 size-4 accent-[var(--accent)]" />
      <span>{label}{description && <span className="block text-xs text-[var(--muted)]">{description}</span>}</span>
    </label>
  );
}

// ---- Layout --------------------------------------------------------------------------
export function Card({ title, actions, children, className, subtitle }: { title?: ReactNode; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cx("rounded-xl border border-[var(--border)] bg-[var(--surface)]", className)}>
      {(title || actions) && (
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3">
          <div>
            {title && <h2 className="text-sm font-semibold">{title}</h2>}
            {subtitle && <p className="text-xs text-[var(--muted)]">{subtitle}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

/** When a page is embedded as a tab (e.g. inside Results) its own title is hidden; actions stay available. */
export const EmbeddedCtx = createContext(false);

export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  const embedded = useContext(EmbeddedCtx);
  if (embedded) return actions ? <div className="mb-3 flex flex-wrap items-center justify-end gap-2">{actions}</div> : null;
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-[var(--muted)]">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Stat({ label, value, sub, icon }: { label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4">
      <div className="flex items-center justify-between text-xs font-medium text-[var(--muted)]">{label}{icon}</div>
      <div className="mt-1.5 text-2xl font-semibold tabular-nums">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-[var(--muted)]">{sub}</div>}
    </div>
  );
}

export function EmptyState({ title, children, icon, action }: { title: string; children?: ReactNode; icon?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-[var(--border)] px-6 py-10 text-center">
      <div className="text-[var(--muted)]">{icon || <CircleDashed className="size-6" aria-hidden />}</div>
      <p className="text-sm font-medium">{title}</p>
      {children && <div className="max-w-md text-xs text-[var(--muted)]">{children}</div>}
      {action}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return <div className="flex items-center gap-2 py-6 text-sm text-[var(--muted)]" role="status"><Loader2 className="size-4 animate-spin" aria-hidden />{label}…</div>;
}

export function ErrorBox({ error, onRetry }: { error: string | null; onRetry?: () => void }) {
  if (!error) return null;
  return (
    <div role="alert" className="flex items-start gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
      <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span className="flex-1">{error}</span>
      {onRetry && <button className="underline" onClick={onRetry}>Retry</button>}
    </div>
  );
}

export function Notice({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "warning" }) {
  return (
    <div className={cx("flex items-start gap-2 rounded-lg border px-3 py-2 text-xs",
      tone === "info" ? "border-[var(--border)] bg-[var(--surface-2)] text-[var(--muted)]" : "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200")}>
      {tone === "info" ? <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden /> : <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />}
      <div>{children}</div>
    </div>
  );
}

// ---- Badges --------------------------------------------------------------------------
export function Badge({ children, className, title }: { children: ReactNode; className?: string; title?: string }) {
  return <span title={title} className={cx("inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-1.5 py-0.5 text-[11px] font-medium whitespace-nowrap", className)}>{children}</span>;
}

const SEV_STYLE: Record<string, { color: string; Icon: typeof OctagonAlert }> = {
  Critical: { color: "var(--status-critical)", Icon: OctagonAlert },
  High: { color: "var(--status-serious)", Icon: AlertTriangle },
  Medium: { color: "var(--status-warning)", Icon: AlertCircle },
  Low: { color: "var(--status-good)", Icon: Info },
  Informational: { color: "var(--status-info)", Icon: Info },
};
export function SeverityBadge({ severity }: { severity: string }) {
  const s = SEV_STYLE[severity] || SEV_STYLE.Informational;
  return <Badge><s.Icon className="size-3" style={{ color: s.color }} aria-hidden />{severity}</Badge>;
}
export const severityColor = (s: string) => (SEV_STYLE[s] || SEV_STYLE.Informational).color;

const TEST_STYLE: Record<string, { color: string; Icon: typeof CheckCircle2 }> = {
  Passed: { color: "var(--status-good)", Icon: CheckCircle2 },
  Failed: { color: "var(--status-critical)", Icon: XCircle },
  Blocked: { color: "var(--status-serious)", Icon: OctagonAlert },
  Skipped: { color: "var(--status-info)", Icon: CircleDashed },
  "Not executed": { color: "var(--status-info)", Icon: CircleDashed },
  "Requires manual verification": { color: "var(--status-warning)", Icon: AlertTriangle },
};
export function TestStatusBadge({ status }: { status: string }) {
  const s = TEST_STYLE[status] || TEST_STYLE.Skipped;
  return <Badge><s.Icon className="size-3" style={{ color: s.color }} aria-hidden />{status}</Badge>;
}
export const testStatusColor = (s: string) => (TEST_STYLE[s] || TEST_STYLE.Skipped).color;

const RUN_STYLE: Record<string, string> = {
  queued: "text-[var(--muted)]", running: "text-[var(--accent-2)]", completed: "text-emerald-600 dark:text-emerald-400",
  partial: "text-amber-600 dark:text-amber-400", paused: "text-amber-600 dark:text-amber-400",
  failed: "text-red-600 dark:text-red-400", cancelled: "text-amber-600 dark:text-amber-400", interrupted: "text-amber-600 dark:text-amber-400",
};
const RUN_LABEL: Record<string, string> = { partial: "partial", completed: "complete" };
export function RunStatus({ status, title }: { status: string; title?: string }) {
  return (
    <Badge className={RUN_STYLE[status]} title={title || (status === "partial" ? "Some selected stages did not finish (for example, the time limit was reached)" : undefined)}>
      {status === "running" ? <Loader2 className="size-3 animate-spin" aria-hidden /> : status === "completed" ? <CheckCircle2 className="size-3" aria-hidden />
        : status === "failed" ? <XCircle className="size-3" aria-hidden /> : status === "partial" ? <AlertTriangle className="size-3" aria-hidden /> : <CircleDashed className="size-3" aria-hidden />}
      {RUN_LABEL[status] || status}
    </Badge>
  );
}

/** Progress ring with a real numerator/denominator. Unknown denominator renders an indeterminate ring, never a guessed percentage. */
export function ProgressRing({ value, total, size = 44, label }: { value: number; total: number | null | undefined; size?: number; label: string }) {
  const r = (size - 6) / 2, c = 2 * Math.PI * r;
  const known = typeof total === "number" && total > 0;
  const frac = known ? Math.min(1, value / (total as number)) : 0.25;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={known ? `${label}: ${value} of ${total}` : `${label}: ${value}, total not known yet`}
      className={known ? undefined : "tp-spin"}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--grid)" strokeWidth={5} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--accent)" strokeWidth={5} strokeLinecap="round"
        strokeDasharray={`${frac * c} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} style={{ transition: "stroke-dasharray 400ms ease" }} />
    </svg>
  );
}

/** Small info tooltip for technical terms (native title + accessible label). */
export function Hint({ text }: { text: string }) {
  return <span tabIndex={0} role="note" aria-label={text} title={text} className="ml-1 inline-flex cursor-help align-middle text-[var(--muted)]"><Info className="size-3.5" aria-hidden /></span>;
}

export function SourceBadge({ source }: { source: string }) {
  const label = source === "ai" ? "AI" : source === "ai_suspected" ? "AI-suspected" : source === "deterministic" ? "Rule-based" : source === "manual" ? "Manual" : source;
  return <Badge className={source.startsWith("ai") ? "text-[var(--accent)]" : "text-[var(--muted)]"}>{label}</Badge>;
}

// ---- Table ---------------------------------------------------------------------------
export function Table({ head, children, className }: { head: ReactNode[]; children: ReactNode; className?: string }) {
  return (
    <div className={cx("scroll-thin overflow-x-auto", className)}>
      <table className="w-full border-collapse text-left text-[13px]">
        <thead><tr className="border-b border-[var(--border)] text-xs text-[var(--muted)]">{head.map((h, i) => <th key={i} className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-[var(--border)]">{children}</tbody>
      </table>
    </div>
  );
}
export const Td = ({ children, className, title }: { children?: ReactNode; className?: string; title?: string }) => <td title={title} className={cx("px-3 py-2 align-top", className)}>{children}</td>;

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: { id: T; label: ReactNode }[] }) {
  return (
    <div role="tablist" className="mb-4 flex flex-wrap gap-1 border-b border-[var(--border)]">
      {items.map((it) => (
        <button key={it.id} role="tab" aria-selected={value === it.id} onClick={() => onChange(it.id)}
          className={cx("-mb-px border-b-2 px-3 py-2 text-sm", value === it.id ? "border-[var(--accent)] font-medium text-[var(--text)]" : "border-transparent text-[var(--muted)] hover:text-[var(--text)]")}>
          {it.label}
        </button>
      ))}
    </div>
  );
}

// ---- Modal / drawer ---------------------------------------------------------------------
export function Modal({ open, onClose, title, children, wide, footer }: { open: boolean; onClose: () => void; title: string; children: ReactNode; wide?: boolean; footer?: ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4 pt-[8vh]" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={onClose}>
          <motion.div role="dialog" aria-modal="true" aria-label={title} onMouseDown={(e) => e.stopPropagation()}
            initial={{ y: 12, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.15 }}
            className={cx("w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] shadow-xl", wide ? "max-w-5xl" : "max-w-lg")}>
            <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
              <h2 className="text-sm font-semibold">{title}</h2>
              <button aria-label="Close" onClick={onClose} className="rounded p-1 hover:bg-[var(--surface-2)]"><X className="size-4" /></button>
            </div>
            <div className="max-h-[75vh] overflow-y-auto p-4 scroll-thin">{children}</div>
            {footer && <div className="flex justify-end gap-2 border-t border-[var(--border)] px-4 py-3">{footer}</div>}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

// ---- Toasts --------------------------------------------------------------------------
type Toast = { id: number; kind: "success" | "error" | "info"; text: string };
const ToastCtx = createContext<(kind: Toast["kind"], text: string) => void>(() => undefined);
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((kind: Toast["kind"], text: string) => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x, { id, kind, text }]);
    window.setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), kind === "error" ? 7000 : 3500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div aria-live="polite" className="pointer-events-none fixed right-4 bottom-4 z-[60] flex w-80 flex-col gap-2">
        <AnimatePresence>
          {items.map((t) => (
            <motion.div key={t.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
              className="pointer-events-auto flex items-start gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-sm shadow-lg">
              {t.kind === "success" ? <CheckCircle2 className="mt-0.5 size-4 text-emerald-600" aria-hidden /> : t.kind === "error" ? <XCircle className="mt-0.5 size-4 text-red-600" aria-hidden /> : <Info className="mt-0.5 size-4 text-[var(--accent)]" aria-hidden />}
              <span>{t.text}</span>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

export function KeyValue({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1.5 text-[13px]">
      {items.map(([k, v]) => (<Fragment key={k}><dt className="text-[var(--muted)]">{k}</dt><dd className="break-words">{v}</dd></Fragment>))}
    </dl>
  );
}
