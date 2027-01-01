import { SettingsPaneFooter } from "../settings/SettingsPaneFooter.jsx";
// CredentialsWorkbench：凭据表单主体（API/任务选项双 tab + 面板 + 保存行），
// 从 CredentialsDialog 抽出的双宿主组件：
//   1. SettingsHubDialog 的 API 区内嵌（常规入口，无二层弹窗）
//   2. CredentialsDialog（仅剩首次配置门 setupMode 一个场景）
// 两个宿主互斥挂载（设置是模态、门弹窗只从上传引导触发），BROWSER_IDS 的
// DOM id 不会同屏重复。状态/保存/校验全部走 useCredentialsController 的
// 单例 store——宿主只是壳。
//
// TaskOptionsPanel 常驻挂载（不随 tab 卸载）的约束沿用 CredentialsDialog
// 头注释结论：其字段 ref 在保存时被统一读取，卸载会复现"切到 API 面板点
// 保存，任务选项静默丢失"。

import { useEffect, useState } from "react";
import { Tabs as TabsPrimitive } from "radix-ui";
import { CREDENTIAL_DOM_IDS } from "./credentials-dom-ids.js";
import { useCredentialsController } from "./useCredentialsController.js";
import { OcrProviderPanels } from "./OcrProviderPanels.jsx";
import { DeepSeekPanel } from "./DeepSeekPanel.jsx";
import { TaskOptionsPanel } from "./TaskOptionsPanel.jsx";
import { Button as ButtonBase } from "../../../../components/Button.jsx";
import { isDesktopRuntime, restartDesktopBackend } from "../../composition/external.js";

// Button.size 在未注解源文件里被推断为必填;unstyled 路径运行时不用 size。
const Button = ButtonBase as any;

const { browser: BROWSER_IDS } = CREDENTIAL_DOM_IDS;

const TABS = [
  { id: "api", label: "API 设置" },
  { id: "task", label: "请求控制" },
];

export function CredentialsWorkbench({
  active = true,
  onOpenTranslationTab,
  onDirtyChange,
}: {
  active?: boolean;
  onOpenTranslationTab?: () => void;
  onDirtyChange?: (dirty: boolean) => void;
} = {}) {
  const { view, feature, handlers, dialogStore } = useCredentialsController();
  const [restartingBackend, setRestartingBackend] = useState(false);

  useEffect(() => {
    if (!active) {
      onDirtyChange?.(false);
    }
  }, [active, onDirtyChange]);

  const setupMode = Boolean(view.setupMode);
  const activeTab = view.activeTab || "api";
  const dialogStatus = view.dialogStatus || { message: "", tone: "" };
  const statusContent = `${dialogStatus.message || ""}`.trim();
  const statusClasses = [
    "upload-status",
    statusContent ? "" : "hidden",
    dialogStatus.tone === "valid" ? "is-valid" : "",
    dialogStatus.tone === "warning" ? "is-warning" : "",
    dialogStatus.tone === "error" ? "is-error" : "",
  ].filter(Boolean).join(" ");
  const showRestartButton = Boolean(view.backendRestartRequired) && isDesktopRuntime();

  async function handleSave() {
    const ok = await handlers?.save?.();
    if (ok !== false) {
      onDirtyChange?.(false);
    }
  }

  async function handleQuickRestartBackend() {
    setRestartingBackend(true);
    feature?.setDialogStatus?.("正在重启本地后端服务…", "warning");
    try {
      await restartDesktopBackend();
      view.store?.actions?.setBackendRestartRequired?.(false);
      feature?.setDialogStatus?.("本地后端已重启，配置已生效", "valid");
    } catch (error) {
      const message = (error as { message?: string })?.message || String(error);
      feature?.setDialogStatus?.(message, "error");
    } finally {
      setRestartingBackend(false);
    }
  }

  return (
    <TabsPrimitive.Root
      className="contents"
      value={activeTab}
      onValueChange={(tab) => feature?.activateCredentialTab(tab)}
    >
      <div
        className="credential-workbench capability-options-form"
        onInput={() => onDirtyChange?.(true)}
        onChange={() => onDirtyChange?.(true)}
      >
        <TabsPrimitive.List
          id={BROWSER_IDS.tabs}
          className={`developer-tabs credential-tabs${setupMode ? " hidden" : ""}`}
          aria-label="接口设置"
        >
          {TABS.map((tab) => (
            <TabsPrimitive.Trigger
              key={tab.id}
              value={tab.id}
              id={tab.id === "api" ? BROWSER_IDS.tabApi : BROWSER_IDS.tabTask}
              className={`developer-tab credential-tab${activeTab === tab.id ? " is-active" : ""}`}
              data-credential-tab={tab.id}
            >
              {tab.label}
            </TabsPrimitive.Trigger>
          ))}
        </TabsPrimitive.List>
        <div className="credential-panels">
          <TabsPrimitive.Content
            value="api"
            forceMount
            hidden={activeTab !== "api"}
            className={`credential-panel${activeTab === "api" ? " is-active" : ""}`}
            data-credential-panel="api"
          >
            <div className="credential-card-grid credential-card-grid-compact credential-api-grid">
              <section className="credential-card">
                <div className="credential-card-head">
                  <h3>{setupMode ? "Step 1 · 文档识别（OCR）" : "文档识别（OCR）"}</h3>
                  <p className="credential-dialog-note">识别 PDF 中的文字、公式与表格，默认使用 PaddleOCR。</p>
                </div>
                <OcrProviderPanels active={active} />
              </section>
              <DeepSeekPanel />
            </div>
          </TabsPrimitive.Content>
          {/* 不套 TabsPrimitive.Content 的理由见 CredentialsDialog 原注释：
              TaskOptionsPanel 自带 role=tabpanel，再包一层语义重复 */}
          <TaskOptionsPanel hidden={activeTab !== "task"} onOpenTranslationTab={onOpenTranslationTab} />
        </div>
        <SettingsPaneFooter active={active}>
        <div className="desktop-footer actions credential-dialog-actions">
          {setupMode ? <>
            <span className="credential-readiness">{view.credentialGate?.uploadReady ? "配置已就绪，可以开始翻译" : "保存 OCR 与翻译密钥后即可开始"}</span>
            <Button className="app-button secondary" onClick={() => dialogStore.close()}>稍后再说</Button>
          </> : null}
          <span
            id={BROWSER_IDS.status}
            className={statusClasses}
            data-tone={dialogStatus.tone || ""}
            role={dialogStatus.tone === "error" || dialogStatus.tone === "warning" ? "alert" : "status"}
          >
            {statusContent}
          </span>
          {showRestartButton ? (
            <Button
              id="browser-credentials-restart-backend-btn"
              className="app-button secondary"
              data-restart-backend-btn=""
              disabled={restartingBackend}
              onClick={handleQuickRestartBackend}
            >
              {restartingBackend ? "正在重启…" : "立即重启本地后端"}
            </Button>
          ) : null}
          <Button
            id={BROWSER_IDS.saveButton}
            className="app-button"
            disabled={restartingBackend}
            onClick={handleSave}
          >
            {setupMode ? "保存并开始使用" : "保存"}
          </Button>
        </div>
        </SettingsPaneFooter>
      </div>
    </TabsPrimitive.Root>
  );
}
