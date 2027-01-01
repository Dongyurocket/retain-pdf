// React-pdf 阅读器视图（RetainPDF Lite：双栏校对、Markdown 预览/导出、下载与本地批注；已移除 AI 问答与云端收藏）。

import { useCallback, useState } from "react";
import { useReaderReactController } from "./hooks/use-reader-react-controller.js";
import {
  ReaderCloseHome,
  ReaderModeTabs,
  ReaderReactBoot,
  ReaderCompareGrid,
  ReaderZoomHud,
  ReaderFab,
  ReaderNotesPanel,
  ReaderMarkdownPanel,
  ReaderSelectionToolbar,
} from "./components/react-pdf/index.js";
import { DownloadToastHost } from "../../shared/react/DownloadToastHost.jsx";

export function ReaderAppReactPdf() {
  const [eyeCare, setEyeCare] = useState(() => {
    try { return localStorage.getItem("retainpdf.reader.eyeCare.v1") === "true"; }
    catch { return false; }
  });
  const toggleEyeCare = () => {
    setEyeCare((enabled) => {
      try { localStorage.setItem("retainpdf.reader.eyeCare.v1", String(!enabled)); } catch { /* storage unavailable */ }
      return !enabled;
    });
  };
  const c = useReaderReactController();
  const { boot, panes, shell, sessionFiles, notes, tools, session } = c;

  const closeTool = useCallback(() => {
    tools.close();
  }, [tools]);

  return (
    <div className="reader-react-root" data-reader-engine="react-pdf" data-eye-care={eyeCare}>
      <ReaderReactBoot
        loading={boot.loading}
        failed={boot.failed}
        text={boot.text}
        percent={boot.percent}
      />

      {/* 整页阅读器：右上角关闭 → 回主页（替代旧 iframe 宿主关闭钮） */}
      <ReaderCloseHome />

      <ReaderModeTabs
        mode={c.mode}
        sourceOnly={c.sourceOnly}
        documentTitle={c.documentTitle}
        onModeChange={c.setModeKeepingPage}
      />

      {c.showHud ? (
        <ReaderFab
          activeTool={tools.active}
          notesCount={notes.count}
          sourceOnly={c.sourceOnly}
          onToggleTool={tools.toggle}
          download={c.download}
        />
      ) : null}

      <ReaderCompareGrid
        mode={c.mode}
        bindShell={shell.bindShell}
        shellEl={shell.shellEl}
        userZoom={c.userZoom}
        compareMode={panes.compareMode}
        shellWidth={shell.shellWidth}
        compareColWidth={shell.compareColWidth}
        rowHeights={c.rowHeights}
        mountSource={panes.mountSource}
        mountTranslated={panes.mountTranslated}
        showSource={panes.showSource}
        showTranslated={panes.showTranslated}
        sourceOnly={c.sourceOnly}
        sourceUrl={sessionFiles.sourceUrl}
        translatedUrl={sessionFiles.translatedUrl}
        sourceFile={sessionFiles.sourceFile}
        translatedFile={sessionFiles.translatedFile}
        sourceState={sessionFiles.sourceState}
        translatedState={sessionFiles.translatedState}
        onRetryPane={sessionFiles.retryPane}
        onMetrics={panes.onMetrics}
        onNumPagesChange={panes.onNumPages}
      />

      {c.showHud ? (
        <ReaderZoomHud
          eyeCare={eyeCare}
          onToggleEyeCare={toggleEyeCare}
          userZoom={c.userZoom}
          onZoomChange={c.onZoomChange}
          currentPage={c.currentPage}
          numPages={panes.hudNumPages}
          mode={c.mode}
          onGoToPage={c.goToPage}
        />
      ) : null}

      <ReaderNotesPanel
        open={tools.isOpen("notes")}
        groups={notes.groups}
        count={notes.count}
        storageError={notes.storageError}
        exportError={notes.exportError}
        onClose={closeTool}
        onJump={c.jumpToNote}
        onUpdateNote={notes.updateNote}
        onRemove={notes.remove}
        onExport={() => notes.exportMarkdown(c.documentTitle)}
      />

      <ReaderMarkdownPanel
        open={tools.isOpen("markdown")}
        jobId={session.jobId}
        sourceOnly={c.sourceOnly}
        onClose={closeTool}
      />

      <ReaderSelectionToolbar
        selection={c.selection}
        onAddNote={c.addNoteFromSelection}
        onDismiss={c.clearSelection}
      />

      <DownloadToastHost />
    </div>
  );
}
