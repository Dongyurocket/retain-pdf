// AppUpdateBanner(React 版 app-update 按钮 + 详情 dialog,蓝图 §5)。
//
// 旧世界"两处 DOM 分属两个宿主"的问题(按钮在 app-settings-dialog 模板,
// 详情 dialog 在 app-shell-header.js)在这里合并成同一个组件:本组件整体挂载
// 在 SettingsHubDialog.jsx"更新"tab 面板下(该面板用 hidden 属性切换,不卸载
// ——见 SettingsHubDialog.jsx 头注释同款处理),按钮与 dialog 都是这里的常驻
// 子节点。dialog 只会在用户点击本组件自己的按钮时才打开(此时"更新"
// tab 必然是激活态、祖先没有 hidden),不存在"父级隐藏时误开 dialog"的场景。
//
// Dialog 渲染层(阶段 C,shadcn 改造):详情 dialog 从原生 <dialog>+
// showModal/close 换成 radix-ui 的 Dialog 原语,不经 src/components/ui/dialog.jsx
// 默认皮肤(className 继续用 desktop-dialog/desktop-shell/app-update-* 这套
// bespoke CSS)。open 受控于本地 useAppUpdateDialogOpen(纯 UI 瞬态,不进
// store——这条既有决策不变),onOpenChange 在 next===false 时统一调用
// setDialogOpen(false),Escape/背板点击/关闭按钮三条路径都走这一个回调。
// 不 forceMount(同 CredentialsDialog.jsx 头注释的结论,避免 hideOthers 永久
// 生效的无障碍缺陷)——本详情 dialog 内容全部是只读展示(状态文案/说明/
// 链接),没有表单输入,关闭时卸载不会丢任何数据。
//
// AppShellHeader.jsx 不再残留 app-update-dialog 模板骨架(3a 遗留,已清理,
// 避免 id 重复违反视觉基线/门禁)。

import { Dialog as DialogPrimitive } from "radix-ui";
import { useStoreSnapshot } from "../../../../shared/react/use-store.js";
import { useHomeServices } from "../../home-services-context.js";
import { useDialogReturnFocus } from "../../../../shared/react/use-dialog-return-focus.js";
import { APP_UPDATE_IDS } from "./app-update-contract.js";
import { useAppUpdateDialogOpen } from "./useAppUpdateDialogOpen.js";
import { Button as ButtonBase } from "../../../../components/Button.jsx";

// Button.size 在未注解源文件里被推断为必填;unstyled 路径运行时不用 size。
const Button = ButtonBase as any;

// 抄自 src/js/features/app-update/view.js:47-60(formatReleaseNotes)——纯函数,
// 逐字符保留,拷贝进本组件(蓝图 §5:AppUpdateBanner agent 范围)。
function formatReleaseNotes(markdown = "") {
  return `${markdown || ""}`
    .replace(/\r\n/g, "\n")
    .split("\n")
    .map((line) => line
      .replace(/^#{1,6}\s+/, "")
      .replace(/^\s*[-*]\s+/, "• ")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/`([^`]+)`/g, "$1")
      .trimEnd())
    .filter((line, index, lines) => line || (index > 0 && lines[index - 1]))
    .join("\n")
    .trim();
}

export function AppUpdateBanner() {
  const services = useHomeServices();
  const { view, handlersRef } = services.appUpdate;
  const state = useStoreSnapshot(view.store);
  const [dialogOpen, setDialogOpen] = useAppUpdateDialogOpen();
  const { onCloseAutoFocus } = useDialogReturnFocus(dialogOpen);

  function handleOpenChange(nextOpen) {
    if (!nextOpen) {
      setDialogOpen(false);
    }
  }

  const hasUpdate = Boolean(state.hasUpdate);
  const panel = state.panel;
  const notesText = formatReleaseNotes(panel.body) || "暂无更新说明。";
  const versionText = panel.latestVersion
    ? `当前 ${panel.currentVersion} · 最新 ${panel.latestVersion}`
    : `当前 ${panel.currentVersion}`;
  const statusText = `${state.statusText || ""}`;
  const statusLabel = hasUpdate ? "发现新版本"
    : state.buttonState === "latest" ? "已是最新"
      : state.buttonState === "checking" ? "正在检查"
        : state.buttonState === "error" ? "检查失败" : "待检查";
  const statusClass = hasUpdate ? "is-available"
    : state.buttonState === "latest" ? "is-latest"
      : state.buttonState === "error" ? "is-error"
        : state.buttonState === "checking" ? "is-checking" : "is-idle";
  const buttonLabel = hasUpdate ? "查看更新详情" : state.buttonState === "checking" ? "正在检查…" : "检查更新";

  return (
    <>
      <section className="credential-card setting-section app-update-card">
        <header className="setting-section-head">
          <div>
            <h3>RetainPDF Lite · 版本与更新</h3>
            <p>查看 RetainPDF Lite 当前版本与独立发布通道（lite-v*）状态，需要详情时再打开更新说明。</p>
          </div>
          <span className={`setting-section-badge app-update-status-badge ${statusClass}`}>{statusLabel}</span>
        </header>
        <div className="app-update-version-row">
          <div className="app-update-version-item">
            <span>当前版本</span>
            <strong>{panel.currentVersion}</strong>
          </div>
          {panel.latestVersion ? <div className="app-update-version-item">
            <span>最新版本</span>
            <strong>{panel.latestVersion}</strong>
          </div> : null}
        </div>
        <p className="credential-dialog-note">{state.buttonTitle || "点击检查更新获取 RetainPDF Lite（lite-v*）的最新版本。"}</p>
        <div className="capability-actions-bar app-update-card-actions">
          <Button
            id={APP_UPDATE_IDS.button}
            className={`app-settings-action app-update-btn${hasUpdate ? " has-update" : ""}`}
            aria-label={buttonLabel}
            title={state.buttonTitle}
            data-update-state={state.buttonState}
            onClick={() => setDialogOpen(true)}
          >
            {buttonLabel}
            <span className="app-update-dot" aria-hidden="true"></span>
          </Button>
        </div>
      </section>
      <DialogPrimitive.Root open={dialogOpen} onOpenChange={handleOpenChange}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="desktop-dialog-overlay app-update-overlay" />
          <DialogPrimitive.Content
            id={APP_UPDATE_IDS.dialog}
            className="desktop-dialog app-update-dialog"
            onCloseAutoFocus={onCloseAutoFocus}
          >
            <div className="desktop-shell app-update-shell">
              <div className="app-update-head">
                <div>
                  <DialogPrimitive.Title asChild>
                    <h2>{panel.title}</h2>
                  </DialogPrimitive.Title>
                  <p>{versionText}</p>
                </div>
                <DialogPrimitive.Close asChild>
                  <Button className="desktop-close app-update-close" aria-label="关闭">×</Button>
                </DialogPrimitive.Close>
              </div>
              <div className="app-update-body">
                <div id={APP_UPDATE_IDS.status} className={`app-update-status${statusText ? "" : " hidden"}`}>{statusText}</div>
                <div className="app-update-notes">{notesText}</div>
              </div>
              <div className="app-update-foot">
                <Button
                  id={APP_UPDATE_IDS.checkButton}
                  className="home-action-btn secondary"
                  onClick={() => handlersRef.current?.onCheck?.()}
                >
                  重新检查
                </Button>
                <a
                  className={`app-update-link${panel.htmlUrl ? "" : " hidden"}`}
                  href={panel.htmlUrl || "#"}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  前往发布页
                </a>
              </div>
            </div>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </>
  );
}
