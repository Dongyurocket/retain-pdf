// home 页 React 编排根（RetainPDF Lite：聚焦上传/翻译与最近任务历史）。
// 已移除 AI 问答、合集、收藏与跨书全文检索浮层；旧 hash/返回态统一回退到任务历史。

import { useCallback, useEffect, useState } from "react";
import { HomeServicesProvider } from "./home-services-context.js";
import type { HomeServices } from "./composition/types.js";
import { AppTopBar } from "./features/app-shell/AppTopBar.jsx";
import { AppBottomBar } from "./features/app-shell/AppBottomBar.jsx";
import { MockModeBanner } from "./features/app-shell/MockModeBanner.jsx";
import { TranslationWorkflowDialog } from "./features/workflow/TranslationWorkflowDialog.jsx";
import { PageRangeDialog } from "./features/upload/PageRangeDialog.jsx";
import {
  RecentJobsLibrary,
  BookDetailDialog,
} from "./features/library/index.js";
import { CredentialsDialog } from "./features/credentials/CredentialsDialog.jsx";
import { GlossariesDialog } from "./features/glossaries/GlossariesDialog.jsx";
import { SettingsHubDialog } from "./features/settings/SettingsHubDialog.jsx";
import { StatusDetailDialog } from "./features/status-detail/StatusDetailDialog.jsx";
import { ReaderDialog } from "./features/reader/ReaderDialog.jsx";
import { SoftReaderHost } from "./features/reader/SoftReaderHost.jsx";
import { DownloadToastHost } from "../../shared/react/DownloadToastHost.jsx";
import {
  normalizeHomeTab,
  readInitialLibraryTabFromReturn,
} from "./features/library/page/useHomeReturnRestore.js";

function HomeShell() {
  const [activeLibraryTab, setActiveLibraryTabState] = useState(readInitialLibraryTabFromReturn);
  // 批量选择工具栏与底部栏共用单一真相：切换视图或退出批量时底部栏稳定恢复。
  const [batchModeActive, setBatchModeActive] = useState(false);

  const handleTabChange = useCallback((nextTab: string) => {
    const resolved = normalizeHomeTab(nextTab);
    setBatchModeActive(false);
    setActiveLibraryTabState(resolved);
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") {
      return undefined;
    }
    const onHashChange = () => {
      const resolved = normalizeHomeTab("", window.location?.hash || "");
      setBatchModeActive(false);
      setActiveLibraryTabState(resolved);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  return (
    <>
      <main id="app-shell" className="page app-shell" data-home-spa="">
        <AppTopBar activeTab={activeLibraryTab} onTabChange={handleTabChange} />
        <MockModeBanner />
        {/* 纸心舞台：上传/翻译与最近任务历史 */}
        <div className="home-paper-stage">
          <RecentJobsLibrary
            batchMode={batchModeActive}
            onBatchModeChange={setBatchModeActive}
          />
          <AppBottomBar showSearch hidden={batchModeActive} />
        </div>
        <button id="open-query-btn" type="button" className="secondary hidden" aria-hidden="true">最近任务</button>
        {/* 3b 占位:最近任务对话框 */}
        <recent-jobs-dialog></recent-jobs-dialog>
        <SettingsHubDialog />
        <TranslationWorkflowDialog />
      </main>
      {/* dialogs.html 区块:upload 域的专业翻译对话框 + credentials 域已 React 化,其余占位(3b) */}
      <CredentialsDialog />
      <GlossariesDialog />
      <developer-auth-dialog></developer-auth-dialog>
      <developer-settings-dialog></developer-settings-dialog>
      <PageRangeDialog />
      <StatusDetailDialog />
      <ReaderDialog />
      {/* 软打开阅读器：全屏层，主页不卸载（关 × 不刷新） */}
      <SoftReaderHost />
      <BookDetailDialog />
      <DownloadToastHost />
    </>
  );
}

export function HomeApp({ services }: { services: HomeServices }) {
  return (
    <HomeServicesProvider value={services}>
      <HomeShell />
    </HomeServicesProvider>
  );
}
