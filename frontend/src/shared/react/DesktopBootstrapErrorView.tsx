import { useState } from "react";

export interface DesktopBootstrapErrorViewProps {
  error: unknown;
  onRetry?: () => Promise<unknown> | unknown;
}

export function DesktopBootstrapErrorView({
  error,
  onRetry,
}: DesktopBootstrapErrorViewProps) {
  const [retrying, setRetrying] = useState(false);
  const message = error instanceof Error
    ? error.message
    : (typeof error === "string" && error.trim() ? error.trim() : String(error || "未知错误"));

  async function handleRetry() {
    if (!onRetry || retrying) return;
    setRetrying(true);
    try {
      await onRetry();
    } finally {
      setRetrying(false);
    }
  }

  return (
    <main
      id="desktop-bootstrap-error"
      data-desktop-bootstrap-error="true"
      role="alert"
      className="flex min-h-screen items-center justify-center bg-background p-6 text-foreground"
    >
      <section className="w-full max-w-md rounded-2xl border border-border bg-card p-6 shadow-sm">
        <h1 className="text-lg font-semibold text-foreground">
          桌面配置加载失败
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
          未能从本地桌面宿主读取运行配置与后端端口，已停止页面初始化，避免误连错误端口。请检查桌面服务状态后重试。
        </p>
        <p
          id="desktop-bootstrap-error-message"
          className="mt-3 rounded-lg border border-border bg-muted/50 px-3 py-2 font-mono text-xs text-destructive"
        >
          {message}
        </p>
        {onRetry ? (
          <div className="mt-5 flex justify-end">
            <button
              id="desktop-bootstrap-retry-btn"
              type="button"
              className="app-button"
              disabled={retrying}
              onClick={() => void handleRetry()}
            >
              {retrying ? "正在重试…" : "重试加载"}
            </button>
          </div>
        ) : null}
      </section>
    </main>
  );
}
