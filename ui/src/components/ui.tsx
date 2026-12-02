import { AlertTriangle, CheckCircle2, CircleDashed, Info, Loader2, X, XCircle } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { dismissToast, useStore } from "../store";
import { classes } from "../util";

export function Button(props: {
  children: ReactNode;
  onClick?: () => void;
  kind?: "primary" | "secondary" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
  disabled?: boolean;
  busy?: boolean;
  icon?: ReactNode;
  title?: string;
  type?: "button" | "submit";
  className?: string;
}) {
  const { kind = "secondary", size = "md" } = props;
  return (
    <button
      type={props.type || "button"}
      className={classes("btn", `btn-${kind}`, `btn-${size}`, props.className)}
      onClick={props.onClick}
      disabled={props.disabled || props.busy}
      title={props.title}
    >
      {props.busy ? <Loader2 className="spin" size={16} /> : props.icon}
      <span>{props.children}</span>
    </button>
  );
}

export function Spinner({ size = 18 }: { size?: number }) {
  return <Loader2 className="spin" size={size} />;
}

export function Progress({ value, tone }: { value: number | null | undefined; tone?: string }) {
  const indeterminate = value === null || value === undefined;
  return (
    <div className={classes("progress", indeterminate && "indeterminate", tone && `tone-${tone}`)}>
      <div className="bar" style={indeterminate ? undefined : { width: `${Math.max(2, Math.min(100, value!))}%` }} />
    </div>
  );
}

export function StatusIcon({ ok, busy }: { ok: boolean | null | undefined; busy?: boolean }) {
  if (busy) return <Loader2 className="spin icon-muted" size={20} />;
  if (ok === true) return <CheckCircle2 className="icon-good" size={20} />;
  if (ok === false) return <XCircle className="icon-bad" size={20} />;
  return <CircleDashed className="icon-muted" size={20} />;
}

export function Badge({ children, tone = "neutral", title }: { children: ReactNode; tone?: string; title?: string }) {
  return (
    <span className={`badge tone-${tone}`} title={title}>
      {children}
    </span>
  );
}

export function Callout({
  tone = "info",
  title,
  children,
  actions,
}: {
  tone?: "info" | "warn" | "bad" | "good";
  title?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  const Icon = tone === "bad" ? XCircle : tone === "warn" ? AlertTriangle : tone === "good" ? CheckCircle2 : Info;
  return (
    <div className={`callout tone-${tone}`}>
      <Icon size={20} className="callout-icon" />
      <div className="callout-body">
        {title && <div className="callout-title">{title}</div>}
        {children && <div className="callout-text">{children}</div>}
        {actions && <div className="callout-actions">{actions}</div>}
      </div>
    </div>
  );
}

export function Modal({
  title,
  onClose,
  children,
  footer,
  width = 560,
  dismissable = true,
}: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  width?: number;
  dismissable?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && dismissable) onClose();
    };
    window.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLElement>("input, textarea, select, button.btn-primary")?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, dismissable]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && dismissable && onClose()}>
      <div className="modal" style={{ width }} ref={ref} role="dialog" aria-modal="true">
        <div className="modal-head">
          <h2>{title}</h2>
          {dismissable && (
            <button className="icon-btn" onClick={onClose} aria-label="Close">
              <X size={18} />
            </button>
          )}
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Drawer({ onClose, children, width = 640 }: { onClose: () => void; children: ReactNode; width?: number }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="drawer-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer" style={{ width }}>
        <button className="icon-btn drawer-close" onClick={onClose} aria-label="Close">
          <X size={18} />
        </button>
        {children}
      </aside>
    </div>
  );
}

export function Field({ label, help, children, error }: { label: ReactNode; help?: ReactNode; children: ReactNode; error?: string }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {error ? <span className="field-error">{error}</span> : help ? <span className="field-help">{help}</span> : null}
    </label>
  );
}

export function Empty({ icon, title, children }: { icon?: ReactNode; title: ReactNode; children?: ReactNode }) {
  return (
    <div className="empty">
      {icon && <div className="empty-icon">{icon}</div>}
      <h3>{title}</h3>
      {children}
    </div>
  );
}

export function Toasts() {
  const toasts = useStore((s) => s.toasts);
  return (
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={`toast tone-${t.kind === "error" ? "bad" : t.kind === "success" ? "good" : "info"}`}>
          <span>{t.text}</span>
          <button className="icon-btn" onClick={() => dismissToast(t.id)} aria-label="Dismiss">
            <X size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
}: {
  tabs: { id: T; label: ReactNode; count?: number | null }[];
  value: T;
  onChange: (id: T) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          className={classes("tab", value === t.id && "active")}
          aria-selected={value === t.id}
          onClick={() => onChange(t.id)}
        >
          {t.label}
          {t.count !== undefined && t.count !== null && <span className="tab-count">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}
