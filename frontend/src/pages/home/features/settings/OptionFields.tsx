import type { ReactNode } from "react";

export function SelectField({ label, value, onChange, choices, children }: {
  label: string; value: string | number; onChange: (value: string) => void;
  choices?: readonly (readonly [string | number, string])[]; children?: ReactNode;
}) {
  return <label className="credential-option-field"><span>{label}</span>
    <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
      {choices?.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      {children}
    </select>
  </label>;
}

export function NumberField({ label, value, onChange, min = 0, max, step = "any" }: {
  label: string; value: number; onChange: (value: number) => void; min?: number; max?: number; step?: string;
}) {
  return <label className="credential-option-field"><span>{label}</span>
    <input aria-label={label} type="number" min={min} max={max} step={step} required value={value}
      onChange={(event) => onChange(event.target.valueAsNumber)} />
  </label>;
}

export function ToggleField({ label, value, onChange }: {
  label: string; value: boolean; onChange: (value: boolean) => void;
}) {
  return <label className="credential-option-field">
    <span><input type="checkbox" checked={value} onChange={(event) => onChange(event.target.checked)} /> {label}</span>
  </label>;
}
