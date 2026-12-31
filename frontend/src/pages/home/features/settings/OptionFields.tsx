import { useEffect, useState, type ReactNode } from "react";

const ALERT_CLASSES = {
  status: "setting-alert",
  success: "setting-alert setting-alert-success",
  warning: "setting-alert setting-alert-warning",
  error: "setting-alert setting-alert-error",
};

export function SettingSection({ title, description, badge, actions, children, className = "", ...attributes }: {
  title: string; description?: string; badge?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string;
  [attribute: `data-${string}`]: string | undefined;
}) {
  return <section className={`credential-card setting-section ${className}`.trim()} {...attributes}>
    <header className="setting-section-head">
      <div><h3>{title}</h3>{description ? <p>{description}</p> : null}</div>
      {badge ? <span className="setting-section-badge">{badge}</span> : null}
      {actions}
    </header>
    {children}
  </section>;
}

export function SettingDisclosure({ title, badge, children, className = "" }: {
  title: string; badge?: ReactNode; children: ReactNode; className?: string;
}) {
  const [open, setOpen] = useState(false);
  return <details
    className={`setting-disclosure ${className}`.trim()}
    onToggle={(event) => setOpen((event.currentTarget as HTMLDetailsElement).open)}
  >
    <summary aria-expanded={open ? "true" : "false"}>
      <span>{title}</span>{badge ? <span className="setting-disclosure-badge">{badge}</span> : null}
    </summary>
    <div className="setting-disclosure-content">{children}</div>
  </details>;
}

export function SettingAlert({ tone = "status", children, action }: {
  tone?: "status" | "success" | "warning" | "error"; children: ReactNode; action?: ReactNode;
}) {
  return <p className={ALERT_CLASSES[tone]} role={tone === "warning" || tone === "error" ? "alert" : "status"}>
    <span className="setting-alert-message">{children}</span>
    {action ? <span className="setting-alert-action-slot">{action}</span> : null}
  </p>;
}

export function SelectField({ label, value, onChange, choices, children, disabled = false, hint }: {
  label: string; value: string | number; onChange: (value: string) => void;
  choices?: readonly (readonly [string | number, string])[]; children?: ReactNode;
  disabled?: boolean; hint?: string;
}) {
  return <label className={disabled ? "credential-option-field is-disabled" : "credential-option-field"}><span>{label}</span>
    <select aria-label={label} value={value} disabled={disabled} onChange={(event) => onChange(event.target.value)}>
      {choices?.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      {children}
    </select>
    {hint ? <span className="muted credential-option-hint">{hint}</span> : null}
  </label>;
}

export function NumberField({ label, value, onChange, min = 0, max, step = "any", hint, placeholder, disabled = false }: {
  label: string; value: number; onChange: (value: number) => void; min?: number; max?: number; step?: string;
  hint?: string; placeholder?: string; disabled?: boolean;
}) {
  // Keep an empty editing draft local so NaN never reaches configuration state.
  const [draft, setDraft] = useState<string | null>(null);
  useEffect(() => { setDraft(null); }, [value]);
  return <label className={disabled ? "credential-option-field is-disabled" : "credential-option-field"}><span>{label}</span>
    <input aria-label={label} type="number" min={min} max={max} step={step}
      placeholder={placeholder}
      disabled={disabled}
      value={draft ?? (Number.isFinite(value) ? value : "")}
      onBlur={() => setDraft(null)}
      onChange={(event) => {
        setDraft(event.target.value);
        if (Number.isFinite(event.target.valueAsNumber)) onChange(event.target.valueAsNumber);
      }} />
    {hint ? <span className="muted credential-option-hint">{hint}</span> : null}
  </label>;
}

export function ToggleField({ label, description, value, onChange, disabled = false }: {
  label: string; description?: string; value: boolean; onChange: (value: boolean) => void; disabled?: boolean;
}) {
  return <label className={disabled ? "credential-option-field setting-toggle-field is-disabled" : "credential-option-field setting-toggle-field"}>
    <span className="setting-toggle-copy">
      <span className="setting-toggle-label">{label}</span>
      {description ? <span className="setting-toggle-description">{description}</span> : null}
    </span>
    <span className="setting-pill-switch">
      <input type="checkbox" aria-label={label} checked={value} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <span className="setting-pill-track" aria-hidden="true"><span /></span>
    </span>
  </label>;
}
