// SettingsHubDialog v2：左导航 + 右内容区（原"门厅弹窗"横向 pill 布局退役）。
//
// 布局：左侧竖排导航（图标+名称，Radix Tabs orientation=vertical，方向键可用），
// 右侧内容窗格（每区自带标题行 + 正文，独立滚动）。外观区升格为主题卡片网格
// 的主舞台；API 区已内嵌 CredentialsWorkbench，首次配置门复用同一
// 工作台；术语表仍由独立 GlossariesDialog 承载。
//
// 【测试契约，改版不许破】（credentials/glossaries/app-update component tests）：
// - #app-settings-dialog / #app-settings-close-btn
// - [data-settings-tab="api|glossary|appearance|update"] 可点击
// - [data-settings-panel=…] forceMount + hidden 属性切换（测试断言 .hidden）
// - #glossary-btn 打开术语表；旧 #credentials-btn 在 v2 基线已退役
// - 外观面板 #theme-appearance-panel 与 #theme-option-<id>
//
// 开合状态跨子树走 settings-hub-dialog-store；tab 切换是子树内瞬态（useState）。
// 不 forceMount Dialog 的 Content/Overlay（Radix hideOthers 依赖真实
// mount/unmount，见 CredentialsDialog 头注释）。AppUpdateBanner 的挂载生命
// 周期说明见旧版头注释结论：后台自检由 composition 的纯逻辑控制器驱动，
// 与本组件是否挂载无关。

import { useCallback, useEffect, useState } from "react";
import { Dialog as DialogPrimitive, Tabs as TabsPrimitive } from "radix-ui";
import { useHomeServices } from "../../home-services-context.js";
import { useDialogState } from "../../state/use-dialog-state.js";
import { useDialogReturnFocus } from "../../../../shared/react/use-dialog-return-focus.js";
import { APP_SETTINGS_DIALOG_IDS } from "../credentials/credentials-dom-ids.js";
import { AppUpdateBanner } from "../app-update/AppUpdateBanner.jsx";
import { CredentialsWorkbench } from "../credentials/CredentialsWorkbench.jsx";
import { SettingsPaneFooterContext } from "./SettingsPaneFooter.jsx";
import { ThemeAppearancePanel } from "./ThemeAppearancePanel.jsx";
import { RenderOptionsPanel } from "./RenderOptionsPanel.jsx";
import { TranslationOptionsPanel } from "./TranslationOptionsPanel.jsx";
import { RuntimeOptionsPanel } from "./RuntimeOptionsPanel.jsx";
import { McpIntegrationPanel } from "./McpIntegrationPanel.jsx";
import { Button as ButtonBase } from "../../../../components/Button.jsx";
import { ConfirmActionDialog } from "../../../../shared/react/ConfirmActionDialog.jsx";

// Button.size 在未注解源文件里被推断为必填;unstyled 路径运行时不用 size。
const Button = ButtonBase as any;

function IconKey(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path d="M14.5 9.5a4 4 0 1 1-1.2 2.86L5 20.65 3.35 19 11.6 10.7A4 4 0 0 1 14.5 9.5Z" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M18 6.5h.01" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
    </svg>
  );
}
function IconTranslation(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path d="M4 4.5h10a2 2 0 0 1 2 2v13H6a2 2 0 0 0-2 2v-17Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
      <path d="M8 9h4M8 12h3M18 7l3 9m-5 0h4m-3-3h3" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
}
function IconRender(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path d="M4 5h16M4 12h16M4 19h16" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
      <circle cx="9" cy="5" r="2" fill="var(--paper)" stroke="currentColor" strokeWidth="1.7" />
      <circle cx="15" cy="12" r="2" fill="var(--paper)" stroke="currentColor" strokeWidth="1.7" />
      <circle cx="8" cy="19" r="2" fill="var(--paper)" stroke="currentColor" strokeWidth="1.7" />
    </svg>
  );
}
function IconRuntime(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <rect x="4" y="4" width="16" height="6" rx="1.5" stroke="currentColor" strokeWidth="1.7" />
      <rect x="4" y="14" width="16" height="6" rx="1.5" stroke="currentColor" strokeWidth="1.7" />
      <path d="M7 7h.01M7 17h.01M10 7h7M10 17h7" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
}
function IconMcp(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path d="M9 7V4m6 3V4M7 7h10v4a5 5 0 0 1-10 0V7Z" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M12 16v4m-3 0h6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
}
function IconGlossary(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path d="M5 4h14v16H5zM8 8h8M8 12h8M8 16h5" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3 6v14a2 2 0 0 0 2 2h14" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
}
function IconAppearance(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path d="M12 3a9 9 0 1 0 9 9c0-.5-.04-1-.12-1.48a5 5 0 0 1-6.4-6.4A9 9 0 0 0 12 3Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
      <circle cx="8.5" cy="10" r="1.1" fill="currentColor" />
      <circle cx="11.5" cy="7.2" r="1.1" fill="currentColor" />
      <circle cx="15.2" cy="9" r="1.1" fill="currentColor" />
    </svg>
  );
}
function IconUpdates(props) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" {...props}>
      <path d="M20 7v5h-5M4 17v-5h5" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M5.6 9a7 7 0 0 1 11.7-2L20 12M4 12l2.7 5a7 7 0 0 0 11.7-2" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

const TABS = [
  { id: "api", label: "API 设置", Icon: IconKey },
  { id: "translation", label: "翻译与 Agent", Icon: IconTranslation },
  { id: "rendering", label: "渲染与排版", Icon: IconRender },
  { id: "runtime", label: "运行与存储", Icon: IconRuntime },
  { id: "mcp", label: "MCP 与 Skills", Icon: IconMcp },
  { id: "glossary", label: "术语表", Icon: IconGlossary },
  { id: "appearance", label: "外观", Icon: IconAppearance },
  { id: "update", label: "更新", Icon: IconUpdates },
];

const PANE_HEADS = {
  runtime: { title: "运行与存储", desc: "查看字体与排版工具的就绪状态，管理桌面本地服务。" },
  mcp: { title: "MCP 与 Skills", desc: "一键接入外部 Agent 客户端，自动复用本地安全凭证并管理内置 Skills 套件。" },
  translation: { title: "翻译与 Agent", desc: "配置翻译模式、公式模式、上下文与术语策略、自定义规则及多轮 Agent。" },
  rendering: { title: "渲染与排版", desc: "配置排版引擎、字体和版面；已有译文也可原地重渲染。" },
  api: { title: "API 设置", desc: "配置 OCR 令牌、翻译模型与接口，以及并发、超时、重试和思考强度，保存后立即生效。" },
  glossary: { title: "术语表", desc: "维护固定译法、保留词和专业术语偏好。" },
  appearance: { title: "外观", desc: "选择界面配色，立即生效并记住本机选择。" },
  update: { title: "更新", desc: "查看 RetainPDF Lite 当前版本，并从独立发布通道（lite-v*）重新检查更新。" },
};

function PaneHead({ tab, children }: { tab: keyof typeof PANE_HEADS; children?: React.ReactNode }) {
  const head = PANE_HEADS[tab];
  return (
    <header className="app-settings-pane-head">
      <h3>{head.title}</h3>
      <p>{head.desc}</p>
      {children}
    </header>
  );
}

export function SettingsHubDialog() {
  const services = useHomeServices();
  const [footerHost, setFooterHost] = useState<HTMLDivElement | null>(null);
  const { dialogStore } = services.settingsHub;
  const dialogState = useDialogState(dialogStore);
  const open = Boolean(dialogState.open);
  const { onCloseAutoFocus } = useDialogReturnFocus(open);
  const [activeTab, setActiveTab] = useState(dialogState.payload?.tab || "api");
  const [dirtyTabs, setDirtyTabs] = useState<Set<string>>(() => new Set());
  const [pendingNav, setPendingNav] = useState<{ kind: "tab"; tab: string } | { kind: "close" } | null>(null);
  const [resetTokens, setResetTokens] = useState({
    translation: 0,
    rendering: 0,
    runtime: 0,
  });

  const setTabDirty = useCallback((tabId: string, dirty: boolean) => {
    setDirtyTabs((prev) => {
      const has = prev.has(tabId);
      if (has === dirty) return prev;
      const next = new Set(prev);
      if (dirty) next.add(tabId);
      else next.delete(tabId);
      return next;
    });
  }, []);

  const markApiDirty = useCallback((dirty: boolean) => setTabDirty("api", dirty), [setTabDirty]);
  const markTranslationDirty = useCallback((dirty: boolean) => setTabDirty("translation", dirty), [setTabDirty]);
  const markRenderingDirty = useCallback((dirty: boolean) => setTabDirty("rendering", dirty), [setTabDirty]);
  const markRuntimeDirty = useCallback((dirty: boolean) => setTabDirty("runtime", dirty), [setTabDirty]);

  useEffect(() => {
    if (open) {
      setActiveTab(dialogState.payload?.tab || "api");
      setDirtyTabs(new Set());
      setPendingNav(null);
    }
  }, [open]);

  // API 区内嵌凭据工作台：进入 api tab 时从凭据状态回填表单（不开二层弹窗）。
  // forceMount 保证面板已挂载；rAF 再补一次，避免 ref 尚未挂上导致密码框空白、保存读到空串。
  useEffect(() => {
    if (!open || activeTab !== "api") {
      return;
    }
    const prepare = () => services.credentials?.feature?.prepareCredentialsPanels?.();
    prepare();
    const raf = requestAnimationFrame(prepare);
    return () => cancelAnimationFrame(raf);
  }, [open, activeTab, services]);

  function handleTabChange(nextTab: string) {
    if (nextTab === activeTab) return;
    if (dirtyTabs.has(activeTab)) {
      setPendingNav({ kind: "tab", tab: nextTab });
      return;
    }
    setActiveTab(nextTab);
  }

  function handleOpenChange(nextOpen: boolean) {
    if (!nextOpen) {
      if (dirtyTabs.size > 0) {
        setPendingNav({ kind: "close" });
        return;
      }
      dialogStore.close();
    }
  }

  function resetPanelsForDiscard(tabId?: string) {
    if (!tabId || tabId === "api") {
      services.credentials?.feature?.prepareCredentialsPanels?.();
    }
    setResetTokens((prev) => {
      if (!tabId) {
        return {
          translation: prev.translation + 1,
          rendering: prev.rendering + 1,
          runtime: prev.runtime + 1,
        };
      }
      if (tabId === "translation" || tabId === "rendering" || tabId === "runtime") {
        return { ...prev, [tabId]: prev[tabId] + 1 };
      }
      return prev;
    });
  }

  function confirmDiscardAndProceed() {
    const action = pendingNav;
    setPendingNav(null);
    if (!action) return;
    if (action.kind === "tab") {
      resetPanelsForDiscard(activeTab);
      setTabDirty(activeTab, false);
      setActiveTab(action.tab);
      return;
    }
    resetPanelsForDiscard();
    setDirtyTabs(new Set());
    dialogStore.close();
  }

  function openGlossaries() {
    services.glossaries.dialogStore.open();
  }

  function panelClass(tab: string) {
    // 纯字面量拼接（含空格分隔），避开 v4 扫描器的 `x${y}` 模板坑
    return activeTab === tab ? "app-settings-panel is-current" : "app-settings-panel";
  }

  const activeTabLabel = TABS.find((t) => t.id === activeTab)?.label || "当前页";

  return (
    <SettingsPaneFooterContext.Provider value={footerHost}>
    <DialogPrimitive.Root open={open} onOpenChange={handleOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="desktop-dialog-overlay" />
        <DialogPrimitive.Content
          id={APP_SETTINGS_DIALOG_IDS.dialog}
          className="desktop-dialog app-settings-dialog"
          onCloseAutoFocus={onCloseAutoFocus}
        >
          <div className="desktop-shell app-settings-shell">
            <TabsPrimitive.Root
              className="app-settings-layout"
              orientation="vertical"
              value={activeTab}
              onValueChange={handleTabChange}
            >
              <aside className="app-settings-rail">
                <DialogPrimitive.Title asChild>
                  <h2>设置</h2>
                </DialogPrimitive.Title>
                <TabsPrimitive.List className="app-settings-nav" aria-label="设置分类">
                  {TABS.map(({ id, label, Icon }) => {
                    const dirty = dirtyTabs.has(id);
                    return (
                      <TabsPrimitive.Trigger
                        key={id}
                        value={id}
                        className={activeTab === id ? "is-active" : ""}
                        data-settings-tab={id}
                        data-dirty={dirty ? "true" : undefined}
                      >
                        <Icon />
                        <span>{label}</span>
                        {dirty ? (
                          <span
                            className="ml-auto inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-destructive"
                            title="有未保存更改"
                            aria-label="未保存"
                          />
                        ) : null}
                      </TabsPrimitive.Trigger>
                    );
                  })}
                </TabsPrimitive.List>
              </aside>

              <div className="app-settings-pane">
                <PaneHead tab={activeTab as keyof typeof PANE_HEADS}>
                <DialogPrimitive.Close asChild>
                  <Button
                    id={APP_SETTINGS_DIALOG_IDS.closeButton}
                    className="dialog-close-btn app-settings-close"
                    aria-label="关闭"
                  >
                    ×
                  </Button>
                </DialogPrimitive.Close>
                </PaneHead>

                <TabsPrimitive.Content value="translation" forceMount hidden={activeTab !== "translation"} className={panelClass("translation")} data-settings-panel="translation">
                  <TranslationOptionsPanel
                    active={open && activeTab === "translation"}
                    onOpenApiTab={() => handleTabChange("api")}
                    onDirtyChange={markTranslationDirty}
                    resetToken={resetTokens.translation}
                  />
                </TabsPrimitive.Content>
                <TabsPrimitive.Content value="rendering" forceMount hidden={activeTab !== "rendering"} className={panelClass("rendering")} data-settings-panel="rendering">
                  <RenderOptionsPanel
                    active={open && activeTab === "rendering"}
                    onDirtyChange={markRenderingDirty}
                    resetToken={resetTokens.rendering}
                  />
                </TabsPrimitive.Content>
                <TabsPrimitive.Content value="runtime" forceMount hidden={activeTab !== "runtime"} className={panelClass("runtime")} data-settings-panel="runtime">
                  <RuntimeOptionsPanel
                    active={open && activeTab === "runtime"}
                    onDirtyChange={markRuntimeDirty}
                    resetToken={resetTokens.runtime}
                  />
                </TabsPrimitive.Content>
                <TabsPrimitive.Content value="mcp" forceMount hidden={activeTab !== "mcp"} className={panelClass("mcp")} data-settings-panel="mcp">
                  <McpIntegrationPanel active={open && activeTab === "mcp"} />
                </TabsPrimitive.Content>
                <TabsPrimitive.Content
                  value="api"
                  forceMount
                  hidden={activeTab !== "api"}
                  className={panelClass("api")}
                  data-settings-panel="api"
                >
                  {/* 凭据工作台直接内嵌（无二层弹窗）；透传 active 避免设置关闭时后台探测。 */}
                  <CredentialsWorkbench
                    active={open && activeTab === "api"}
                    onOpenTranslationTab={() => handleTabChange("translation")}
                    onDirtyChange={markApiDirty}
                  />
                </TabsPrimitive.Content>

                <TabsPrimitive.Content
                  value="glossary"
                  forceMount
                  hidden={activeTab !== "glossary"}
                  className={panelClass("glossary")}
                  data-settings-panel="glossary"
                >
                  <section className="credential-card setting-section">
                    <p className="credential-dialog-note">
                      术语表决定翻译时的固定译法与保留词。可维护多张术语表并
                      按需启用，翻译任务发起时生效。
                    </p>
                    <div className="capability-actions-bar">
                    <Button id={APP_SETTINGS_DIALOG_IDS.glossaryButton} className="app-settings-action" onClick={openGlossaries}>
                      打开术语表
                    </Button>
                    </div>
                  </section>
                </TabsPrimitive.Content>

                <TabsPrimitive.Content
                  value="appearance"
                  forceMount
                  hidden={activeTab !== "appearance"}
                  className={panelClass("appearance")}
                  data-settings-panel="appearance"
                >
                  <ThemeAppearancePanel />
                </TabsPrimitive.Content>

                <TabsPrimitive.Content
                  value="update"
                  forceMount
                  hidden={activeTab !== "update"}
                  className={panelClass("update")}
                  data-settings-panel="update"
                >
                  {/* AppUpdateBanner:按钮 + 详情 dialog 合并一体(蓝图 §5)。
                      挂载生命周期与后台自检解耦的结论见文件头注释。 */}
                  <AppUpdateBanner />
                </TabsPrimitive.Content>
                <div className="app-settings-pane-footer" ref={setFooterHost} />
              </div>
            </TabsPrimitive.Root>
          </div>
          <ConfirmActionDialog
            open={Boolean(pendingNav)}
            title="有未保存的设置更改"
            description={
              pendingNav?.kind === "tab"
                ? `「${activeTabLabel}」中有尚未保存的修改。切换分类将放弃未保存更改。`
                : "设置中存在尚未保存的修改。关闭窗口将放弃这些更改。"
            }
            confirmLabel="放弃更改"
            cancelLabel="继续编辑"
            danger
            onCancel={() => setPendingNav(null)}
            onConfirm={confirmDiscardAndProceed}
          />
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
    </SettingsPaneFooterContext.Provider>
  );
}
