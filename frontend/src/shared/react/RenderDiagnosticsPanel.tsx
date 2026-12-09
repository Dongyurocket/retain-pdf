import { buildRenderDiagnostics } from "../../js/status-detail/render-diagnostics.js";

export function RenderDiagnosticsPanel({ diagnostics }: { diagnostics?: any }) {
  const rows = buildRenderDiagnostics(diagnostics);
  if (!rows) return null;
  return <section className="rounded-lg border border-border bg-popover p-4" aria-label="渲染诊断">
    <h3 className="mb-3 font-medium text-foreground">渲染诊断</h3>
    <dl className="space-y-2 text-sm">
      {rows.map((row) => <div key={row.label} className="break-words">
        <dt className="text-muted-foreground">{row.label}</dt>
        <dd className="text-foreground">{row.value}</dd>
      </div>)}
    </dl>
  </section>;
}
