// Composes full react-pdf reader logic (session → shell → panes → tools → HUD).

import { useCallback, useEffect, useMemo, useRef, type RefObject } from "react";
import { useReaderSession } from "./use-reader-session.js";
import {
  useReaderKeyboard,
  resolveReaderEscapeAction,
} from "./use-reader-keyboard.js";
import { useReaderShell } from "./use-reader-shell.js";
import { useReaderPaneModel } from "./use-reader-pane-model.js";
import { useReaderZoom } from "./use-reader-zoom.js";
import { useReaderModeNavigation } from "./use-reader-mode-navigation.js";
import { useReaderAnnotations } from "./use-reader-annotations.js";
import { useReaderTextSelection } from "./use-reader-text-selection.js";
import { useReaderTools, type ReaderToolsApi } from "./use-reader-tools.js";
import { navigateReaderToHome } from "../components/react-pdf/ReaderCloseHome.js";
import { useCurrentPage } from "../pdf/useCurrentPage.js";
import { usePageRowSync } from "../pdf/usePageRowSync.js";
import { useReadingAnchor } from "../pdf/useReadingAnchor.js";
import { useUrlAnchorJump } from "./use-url-anchor-jump.js";
import type { PageRowHeights } from "../pdf/usePageRowSync.js";
import type { ReaderMode, ReaderPaneLoadState, ReaderSessionState } from "./use-reader-session.js";
import type { ProtectedPdfFile } from "../pdf/useProtectedPdfFile.js";
import type { ReaderPaneModel } from "./use-reader-pane-model.js";
import type { ReaderAnnotationsApi } from "./use-reader-annotations.js";
import type { ReaderTextSelection } from "./use-reader-text-selection.js";
import type { ReaderNote } from "../annotations/types.js";

export type ReaderReactController = {
  session: ReaderSessionState;
  boot: ReaderSessionState["boot"];
  sourceOnly: boolean;
  mode: ReaderMode;
  userZoom: number;
  onZoomChange: (zoom: number) => void;
  shell: {
    bindShell: (node: HTMLDivElement | null) => void;
    shellEl: HTMLElement | null;
    shellWidth: number;
    compareColWidth: number;
    shellRef: RefObject<HTMLDivElement | null>;
  };
  panes: ReaderPaneModel;
  sessionFiles: {
    sourceUrl: string;
    translatedUrl: string;
    sourceFile: ProtectedPdfFile | null;
    translatedFile: ProtectedPdfFile | null;
    sourceState: ReaderPaneLoadState;
    translatedState: ReaderPaneLoadState;
    retryPane: (pane: "source" | "translated") => void;
  };
  rowHeights: PageRowHeights;
  currentPage: number;
  goToPage: (page: number) => void;
  setModeKeepingPage: (next: ReaderMode) => void;
  showHud: boolean;
  tools: ReaderToolsApi;
  notes: ReaderAnnotationsApi;
  selection: ReaderTextSelection | null;
  clearSelection: () => void;
  addNoteFromSelection: (selection: ReaderTextSelection) => void;
  jumpToNote: (note: ReaderNote) => void;
  documentTitle: string;
  download: ReaderSessionState["download"];
};


export function useReaderReactController(): ReaderReactController {
  const session = useReaderSession();
  const tools = useReaderTools();
  const { shellRef, shellEl, shellWidth, compareColWidth, bindShell } = useReaderShell();
  const lockFromShellRef = useRef<(() => { page: number; fraction: number }) | null>(null);
  const primaryPaneForAnchor: "source" | "translated" = session.mode === "translated" ? "translated" : "source";
  const { userZoom, onZoomChange } = useReaderZoom(session.mode, shellRef, {
    lockFromShell: () => lockFromShellRef.current?.() ?? { page: 1, fraction: 0 },
    primaryPane: primaryPaneForAnchor,
    shellEl,
  });

  const panes = useReaderPaneModel(
    {
      mode: session.mode,
      sourceOnly: session.sourceOnly,
      assetsReady: session.assetsReady,
      sourceUrl: session.sourceUrl,
      translatedUrl: session.translatedUrl,
      sourceFile: session.sourceFile,
      translatedFile: session.translatedFile,
    },
    { userZoom, shellWidth },
  );

  const {
    lockFromShell,
    beginModeSwitch,
    goToPage: goToPageWithTotal,
    repinIfRestoring,
  } = useReadingAnchor(shellRef, {
    primaryPane: panes.primaryPane,
    mode: session.mode,
    enabled: !session.boot.loading,
  });
  lockFromShellRef.current = lockFromShell;

  useEffect(() => {
    if (typeof document === "undefined") return;
    const cleanTitle = `${session.title || ""}`.trim();
    document.title = cleanTitle ? `${cleanTitle} · RetainPDF Lite` : "PDF 对照阅读 · RetainPDF Lite";
  }, [session.title]);

  useEffect(() => {
    repinIfRestoring();
  }, [shellWidth, repinIfRestoring]);

  const rowHeights = usePageRowSync(
    shellRef,
    panes.compareMode,
    panes.rowSyncRevision,
    repinIfRestoring,
  );

  const currentPage = useCurrentPage(
    shellRef,
    panes.primaryNumPages,
    !session.boot.loading,
    `${session.mode}-${userZoom}-${panes.metricsTick}`,
    panes.primaryPane,
  );

  const goToPage = useCallback((page: number) => {
    // 取已加载栏的最大页数；未知时传 0，由 clampPageNumber 放行目标页
    const total = Math.max(
      Number(panes.hudNumPages) || 0,
      Number(panes.primaryNumPages) || 0,
      Number(panes.numPagesByPane?.source) || 0,
      Number(panes.numPagesByPane?.translated) || 0,
    );
    goToPageWithTotal(page, total);
  }, [goToPageWithTotal, panes.hudNumPages, panes.primaryNumPages, panes.numPagesByPane]);

  // 深链回跳：支持 ?page_idx=0 与仅 ?block_id=
  useUrlAnchorJump({
    enabled: !session.boot.loading && !session.boot.failed && session.assetsReady,
    numPages: panes.hudNumPages || 0,
    jobId: session.jobId,
    goToPage,
  });

  const { setModeKeepingPage } = useReaderModeNavigation({
    mode: session.mode,
    setMode: session.setMode,
    beginModeSwitch,
  });

  const openNotes = useCallback(() => {
    tools.open("notes");
  }, [tools]);

  const notes = useReaderAnnotations(
    {
      jobId: session.jobId,
      documentId: session.documentId,
    },
    { onAfterAdd: openNotes },
  );

  const { selection, clearSelection } = useReaderTextSelection(
    shellRef,
    !session.boot.loading && !session.boot.failed,
  );

  const handleEscape = useCallback(() => {
    const action = resolveReaderEscapeAction({
      activeTool: tools.active,
      hasSelection: Boolean(selection),
    });
    if (action === "close-tool") {
      tools.close();
      return;
    }
    if (action === "clear-selection") {
      clearSelection();
      return;
    }
    navigateReaderToHome();
  }, [tools.active, tools.close, selection, clearSelection]);

  const addNoteFromSelection = useCallback((sel: ReaderTextSelection) => {
    notes.addFromQuote({
      page: sel.page,
      pane: sel.pane,
      quote: sel.quote,
    });
    clearSelection();
  }, [notes, clearSelection]);

  const jumpToNote = useCallback((note: ReaderNote) => {
    // 若批注在译文/原文栏，尽量切到对应单栏或对照
    if (note.pane === "translated" && session.mode === "source") {
      beginModeSwitch();
      session.setMode("compare");
    } else if (note.pane === "source" && session.mode === "translated") {
      beginModeSwitch();
      session.setMode("compare");
    }
    goToPage(note.page);
  }, [session, beginModeSwitch, goToPage]);

  const showHud = !session.boot.loading && !session.boot.failed;

  useReaderKeyboard({
    mode: session.mode,
    sourceOnly: session.sourceOnly,
    setMode: setModeKeepingPage,
    userZoom,
    onZoomChange,
    currentPage,
    numPages: panes.hudNumPages,
    goToPage,
    shellRef,
    enabled: showHud,
    onEscape: handleEscape,
  });

  // tools 对象引用稳定到 active 变化时
  const toolsApi = useMemo(() => tools, [tools.active, tools.open, tools.close, tools.toggle, tools.isOpen]);

  return {
    session,
    boot: session.boot,
    sourceOnly: session.sourceOnly,
    mode: session.mode,
    userZoom,
    onZoomChange,
    shell: { bindShell, shellEl, shellWidth, compareColWidth, shellRef },
    panes,
    sessionFiles: {
      sourceUrl: session.sourceUrl,
      translatedUrl: session.translatedUrl,
      sourceFile: session.sourceFile,
      translatedFile: session.translatedFile,
      sourceState: session.sourceState,
      translatedState: session.translatedState,
      retryPane: session.retryPane,
    },
    rowHeights,
    currentPage,
    goToPage,
    setModeKeepingPage,
    download: session.download,
    showHud,
    tools: toolsApi,
    notes,
    selection,
    clearSelection,
    addNoteFromSelection,
    jumpToNote,
    documentTitle: session.title || "",
  };
}
