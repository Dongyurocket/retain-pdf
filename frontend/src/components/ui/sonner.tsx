import * as React from "react"
import {
  CircleCheckIcon,
  InfoIcon,
  Loader2Icon,
  OctagonXIcon,
  TriangleAlertIcon,
} from "lucide-react"
import { Toaster as Sonner } from "sonner";
import { THEME_CHANGE_EVENT } from "../../shared/theme/theme.js";

function readSonnerTheme(): "light" | "dark" {
  if (typeof document === "undefined") return "light";
  const root = document.documentElement;
  if (root.classList.contains("theme-dark") || root.dataset.themeGroup === "dark") {
    return "dark";
  }
  return "light";
}

const Toaster = ({
  ...props
}: React.ComponentProps<typeof Sonner>) => {
  const [theme, setTheme] = React.useState<"light" | "dark">(readSonnerTheme);

  React.useEffect(() => {
    const sync = () => setTheme(readSonnerTheme());
    sync();
    window.addEventListener(THEME_CHANGE_EVENT, sync);
    const observer = typeof MutationObserver !== "undefined"
      ? new MutationObserver(sync)
      : null;
    observer?.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-theme-group", "data-theme"],
    });
    return () => {
      window.removeEventListener(THEME_CHANGE_EVENT, sync);
      observer?.disconnect();
    };
  }, []);

  return (
    <Sonner
      theme={theme}
      className="toaster group"
      icons={{
        success: <CircleCheckIcon className="size-4" />,
        info: <InfoIcon className="size-4" />,
        warning: <TriangleAlertIcon className="size-4" />,
        error: <OctagonXIcon className="size-4" />,
        loading: <Loader2Icon className="size-4 animate-spin" />,
      }}
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
          "--border-radius": "var(--radius)"
        } as React.CSSProperties
      }
      {...props} />
  );
}

export { Toaster }
