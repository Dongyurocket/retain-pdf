export function BrandLogo({ collapsed = false }: { collapsed?: boolean }) {
  return (
    <a className="ws-brand" href="https://github.com/Dongyurocket/retain-pdf"
      target="_blank" rel="noopener noreferrer" aria-label="RetainPDF Lite">
      <svg width="28" height="28" viewBox="0 0 32 32" fill="none" stroke="currentColor"
        strokeLinecap="round" strokeLinejoin="round" strokeWidth="2.2" aria-hidden="true">
        <path d="M6 25V5a2 2 0 0 1 2-2h12l6 6v16a2 2 0 0 1-2 2H10"/>
        <path d="M20 3v6h6M12 22V11h3.5a3.5 3.5 0 0 1 0 7H12m4 0 4 4"/>
      </svg>
      {!collapsed && <>RetainPDF <span>Lite</span></>}
    </a>
  );
}
