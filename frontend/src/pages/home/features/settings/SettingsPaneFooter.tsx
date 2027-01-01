import { createContext, useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";

export const SettingsPaneFooterContext = createContext<HTMLDivElement | null>(null);

/** Keeps form actions inside their owning form outside the settings hub. */
export function SettingsPaneFooter({ children, active = true }: { children: ReactNode; active?: boolean }) {
  const host = useContext(SettingsPaneFooterContext);
  if (!active) return null;
  return host ? createPortal(<div className="app-settings-footer-content">{children}</div>, host) : <>{children}</>;
}
