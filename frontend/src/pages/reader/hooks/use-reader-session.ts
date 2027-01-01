// React 阅读会话：
// 1) 解析 job/document → URL
// 2) 原文/译文 PDF 各自独立下载、独立就绪/失败/重试（不再用 Promise.all 互相拖死）
// 3) 任一栏就绪即解除全局遮罩，慢译文期间可先读原文，单栏失败可原地重试

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  loadProtectedPdfFile,
  type ProtectedPdfFile,
} from "../pdf/useProtectedPdfFile.js";
import {
  isMockMode,
  resolveResourceUrl,
  MOCK_DOCUMENT_SOURCE_PDF_URL,
  READER_DIALOG_MESSAGES,
  defaultReaderDataPort,
  defaultReaderPageConfigPort,
  resolveReaderDocumentId,
  resolveReaderArtifactUrl,
  resolveReaderSourcePdf,
  resolveReaderTranslatedPdfUrl,
  READER_PROGRESS_COPY,
} from "../external.js";

export type ReaderMode = "source" | "translated" | "compare";

export type ReaderPaneStatus = "idle" | "loading" | "ready" | "error";

export type ReaderPaneLoadState = {
  status: ReaderPaneStatus;
  error: string;
};

/** 与 legacy ReaderDownloadMenu 相同的下载上下文 */
export type ReaderDownloadContext = {
  fetchProtected: typeof defaultReaderDataPort.fetchProtected;
  jobId: string;
  jobPayload: Record<string, unknown> | null;
  manifestPayload: Record<string, unknown> | null;
  /** 馆藏只读等无 job 时直接用已解析 URL */
  sourceUrl: string;
  translatedUrl: string;
  sourceOnly: boolean;
};

export type ReaderSessionState = {
  jobId: string;
  documentId: string;
  sourceOnly: boolean;
  mode: ReaderMode;
  setMode: (mode: ReaderMode) => void;
  sourceUrl: string;
  translatedUrl: string;
  /** 预下载完成的 PDF 字节；每栏独立管理 */
  sourceFile: ProtectedPdfFile | null;
  translatedFile: ProtectedPdfFile | null;
  sourceState: ReaderPaneLoadState;
  translatedState: ReaderPaneLoadState;
  retryPane: (pane: "source" | "translated") => void;
  /** URL 已解析、可挂载双栏（允许其中一栏仍在加载或失败） */
  assetsReady: boolean;
  boot: {
    loading: boolean;
    percent: number;
    text: string;
    stage: string;
    failed: boolean;
  };
  // display title; react chrome currently does not render it
  title: string;
  download: ReaderDownloadContext;
};

/** Pure helper: append updated_at version query param for non-mock PDF URLs to bust stale HTTP caches. */
export function appendCacheVersionToUrl(rawUrl: string, version: unknown): string {
  const trimmed = `${rawUrl || ""}`.trim();
  const ver = `${version ?? ""}`.trim();
  if (!trimmed || !ver || trimmed.startsWith("mock://")) {
    return trimmed;
  }
  try {
    const isAbsolute = /^https?:\/\//i.test(trimmed);
    let base = "http://127.0.0.1/";
    if (!isAbsolute && typeof window !== "undefined") {
      try {
        const href = window.location?.href;
        if (href && /^https?:\/\//i.test(href)) {
          base = href;
        }
      } catch {
        // Ignore closed or opaque window.location
      }
    }
    const parsed = isAbsolute ? new URL(trimmed) : new URL(trimmed, base);
    if (!parsed.searchParams.has("v")) {
      parsed.searchParams.set("v", ver);
    }
    return isAbsolute
      ? parsed.toString()
      : `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return trimmed;
  }
}

/** Pure helper: compute global boot state from independent pane states. */
export function resolveSessionBootFromPanes(input: {
  sourceUrl: string;
  translatedUrl: string;
  sourceState: ReaderPaneLoadState;
  translatedState: ReaderPaneLoadState;
}): { loading: boolean; failed: boolean; percent: number; text: string; stage: string } {
  const hasSource = Boolean(input.sourceUrl);
  const hasTranslated = Boolean(input.translatedUrl);
  const declaredStates: ReaderPaneLoadState[] = [];
  if (hasSource) declaredStates.push(input.sourceState);
  if (hasTranslated) declaredStates.push(input.translatedState);

  if (declaredStates.length === 0) {
    return {
      loading: false,
      failed: true,
      percent: 100,
      text: READER_PROGRESS_COPY.failed,
      stage: "failed",
    };
  }
  const anyReady = declaredStates.some((s) => s.status === "ready");
  if (anyReady) {
    return {
      loading: false,
      failed: false,
      percent: 100,
      text: READER_PROGRESS_COPY.ready,
      stage: "ready",
    };
  }
  const allError = declaredStates.every((s) => s.status === "error");
  if (allError) {
    const firstError = declaredStates.find((s) => s.error)?.error || "PDF 下载失败，请重试";
    return {
      loading: false,
      failed: true,
      percent: 100,
      text: firstError,
      stage: "failed",
    };
  }
  return {
    loading: true,
    failed: false,
    percent: 45,
    text: hasSource && !hasTranslated ? "正在下载原文 PDF…" : "正在下载 PDF…",
    stage: "download",
  };
}

/** Keep body `reader-mode-*` in sync (legacy CSS + chrome). */
function applyBodyReaderMode(mode: ReaderMode) {
  document.body.classList.remove(
    "reader-mode-source",
    "reader-mode-translated",
    "reader-mode-compare",
  );
  document.body.classList.add(`reader-mode-${mode}`);
}

function isJobIdLikeTitle(title: string, jobId = "") {
  const t = `${title || ""}`.trim();
  const id = `${jobId || ""}`.trim();
  if (!t) return true;
  if (id && (t === id || t === `${id}.pdf`)) return true;
  if (/^\d{8,14}-[0-9a-f]{4,}$/i.test(t)) return true;
  return false;
}

function pickDisplayTitle(jobPayload: Record<string, unknown> | null | undefined, jobId: string) {
  const candidates = [
    jobPayload?.title,
    jobPayload?.display_name,
    jobPayload?.source_file_name,
    (jobPayload as { book_summary?: { source_file_name?: string } } | null)?.book_summary?.source_file_name,
  ];
  for (const raw of candidates) {
    const text = `${raw || ""}`.trim();
    if (text && !isJobIdLikeTitle(text, jobId)) {
      return text.replace(/\.pdf$/i, "");
    }
  }
  return "";
}

function postProgress({
  percent,
  text,
  stage,
}: {
  percent: number;
  text: string;
  stage: string;
}) {
  try {
    window.parent?.postMessage(
      {
        type: READER_DIALOG_MESSAGES.progress,
        stage,
        percent,
        text,
      },
      defaultReaderPageConfigPort.messageTargetOrigin(),
    );
  } catch {
    // ignore
  }
}

type BootState = ReaderSessionState["boot"];

const IDLE_PANE_STATE: ReaderPaneLoadState = { status: "idle", error: "" };

function setBootProgress(
  setBoot: (value: BootState | ((prev: BootState) => BootState)) => void,
  percent: number,
  text: string,
  stage = "progress",
) {
  setBoot({
    loading: true,
    percent,
    text,
    stage,
    failed: false,
  });
  postProgress({ percent, text, stage });
}

export function useReaderSession(): ReaderSessionState {
  const jobId = useMemo(() => defaultReaderPageConfigPort.readerJobId(), []);
  const documentId = useMemo(
    () => (jobId ? "" : resolveReaderDocumentId()),
    [jobId],
  );
  const sourceOnly = Boolean(documentId) && !jobId;

  const [mode, setModeState] = useState<ReaderMode>(sourceOnly ? "source" : "compare");
  const [sourceUrl, setSourceUrl] = useState("");
  const [translatedUrl, setTranslatedUrl] = useState("");
  const [sourceFile, setSourceFile] = useState<ProtectedPdfFile | null>(null);
  const [translatedFile, setTranslatedFile] = useState<ProtectedPdfFile | null>(null);
  const [sourceState, setSourceState] = useState<ReaderPaneLoadState>(IDLE_PANE_STATE);
  const [translatedState, setTranslatedState] = useState<ReaderPaneLoadState>(IDLE_PANE_STATE);
  const [assetsReady, setAssetsReady] = useState(false);
  const [title, setTitle] = useState("");
  const [jobPayload, setJobPayload] = useState<Record<string, unknown> | null>(null);
  const [manifestPayload, setManifestPayload] = useState<Record<string, unknown> | null>(null);
  const [boot, setBoot] = useState<ReaderSessionState["boot"]>({
    loading: true,
    percent: 4,
    text: READER_PROGRESS_COPY.boot,
    stage: "progress",
    failed: false,
  });

  const urlsRef = useRef({ sourceUrl: "", translatedUrl: "" });
  const paneStateRef = useRef({
    source: IDLE_PANE_STATE,
    translated: IDLE_PANE_STATE,
  });
  const paneTokensRef = useRef({ source: 0, translated: 0 });
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const syncBootFromPanes = useCallback(() => {
    const resolved = resolveSessionBootFromPanes({
      sourceUrl: urlsRef.current.sourceUrl,
      translatedUrl: urlsRef.current.translatedUrl,
      sourceState: paneStateRef.current.source,
      translatedState: paneStateRef.current.translated,
    });
    setBoot(resolved);
    postProgress({ percent: resolved.percent, text: resolved.text, stage: resolved.stage });
  }, []);

  const fetchPane = useCallback(async (
    pane: "source" | "translated",
    url: string,
    options: { bypassCache?: boolean } = {},
  ) => {
    const trimmed = `${url || ""}`.trim();
    const token = ++paneTokensRef.current[pane];
    const setFile = pane === "source" ? setSourceFile : setTranslatedFile;
    const setState = pane === "source" ? setSourceState : setTranslatedState;

    if (!trimmed) {
      paneStateRef.current[pane] = IDLE_PANE_STATE;
      setFile(null);
      setState(IDLE_PANE_STATE);
      return;
    }

    const loadingState: ReaderPaneLoadState = { status: "loading", error: "" };
    paneStateRef.current[pane] = loadingState;
    setFile(null);
    setState(loadingState);
    syncBootFromPanes();

    try {
      const file = await loadProtectedPdfFile(
        trimmed,
        defaultReaderDataPort.fetchProtected,
        { bypassCache: Boolean(options.bypassCache) },
      );
      if (!mountedRef.current || paneTokensRef.current[pane] !== token) {
        return;
      }
      if (!file) {
        const errState: ReaderPaneLoadState = {
          status: "error",
          error: pane === "source" ? "原文 PDF 不可用" : "译文 PDF 不可用",
        };
        paneStateRef.current[pane] = errState;
        setFile(null);
        setState(errState);
        syncBootFromPanes();
        return;
      }
      const readyState: ReaderPaneLoadState = { status: "ready", error: "" };
      paneStateRef.current[pane] = readyState;
      setFile(file);
      setState(readyState);
      setAssetsReady(true);
      syncBootFromPanes();
    } catch (err) {
      if (!mountedRef.current || paneTokensRef.current[pane] !== token) {
        return;
      }
      const message = err instanceof Error && err.message
        ? err.message
        : (pane === "source" ? "原文 PDF 下载失败" : "译文 PDF 下载失败");
      const errState: ReaderPaneLoadState = { status: "error", error: message };
      paneStateRef.current[pane] = errState;
      setFile(null);
      setState(errState);
      syncBootFromPanes();
    }
  }, [syncBootFromPanes]);

  const retryPane = useCallback((pane: "source" | "translated") => {
    const url = pane === "source" ? urlsRef.current.sourceUrl : urlsRef.current.translatedUrl;
    if (!url) return;
    // 重试时强制绕过模块级 fileCache，避免命中陈旧数据或异常缓冲。
    void fetchPane(pane, url, { bypassCache: true });
  }, [fetchPane]);

  const setMode = useCallback((next: ReaderMode) => {
    if (sourceOnly && next !== "source") {
      return;
    }
    setModeState(next);
    applyBodyReaderMode(next);
  }, [sourceOnly]);

  useEffect(() => {
    if (sourceOnly) {
      document.documentElement.classList.add("reader-source-only");
    }
    applyBodyReaderMode(mode);
    return () => {
      document.documentElement.classList.remove("reader-source-only");
    };
  }, [sourceOnly, mode]);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      paneTokensRef.current.source += 1;
      paneTokensRef.current.translated += 1;
      urlsRef.current = { sourceUrl: "", translatedUrl: "" };
      paneStateRef.current = { source: IDLE_PANE_STATE, translated: IDLE_PANE_STATE };
      setAssetsReady(false);
      setSourceFile(null);
      setTranslatedFile(null);
      setSourceState(IDLE_PANE_STATE);
      setTranslatedState(IDLE_PANE_STATE);
      setBootProgress(setBoot, 8, READER_PROGRESS_COPY.metadata, "metadata");

      try {
        if (sourceOnly) {
          const url = isMockMode()
            ? MOCK_DOCUMENT_SOURCE_PDF_URL
            : resolveResourceUrl(`/api/v1/documents/${encodeURIComponent(documentId)}/source.pdf`);
          if (cancelled) return;
          urlsRef.current = { sourceUrl: url, translatedUrl: "" };
          setSourceUrl(url);
          setTranslatedUrl("");
          setTitle("");
          setJobPayload(null);
          setManifestPayload(null);
          setAssetsReady(true);
          void fetchPane("source", url);
          return;
        }

        if (!jobId) {
          setBoot({
            loading: false,
            percent: 100,
            text: READER_PROGRESS_COPY.failed,
            stage: "failed",
            failed: true,
          });
          postProgress({ percent: 100, text: READER_PROGRESS_COPY.failed, stage: "failed" });
          return;
        }

        const payload = await defaultReaderDataPort.loadReaderPayload(jobId, { includeMetadata: false });
        if (cancelled) return;

        const source = resolveReaderSourcePdf(payload.manifestPayload);
        const translated = resolveReaderTranslatedPdfUrl(payload.jobPayload, payload.manifestPayload);
        const cacheVersion = (payload.jobPayload as Record<string, unknown> | null)?.updated_at
          || (payload.manifestPayload as Record<string, unknown> | null)?.updated_at
          || "";
        const sourceRaw = (typeof source === "string"
          ? source
          : resolveReaderArtifactUrl(source)) || "";
        const sourceFinal = appendCacheVersionToUrl(sourceRaw, cacheVersion);
        const translatedFinal = appendCacheVersionToUrl(translated || "", cacheVersion);

        urlsRef.current = { sourceUrl: sourceFinal, translatedUrl: translatedFinal };
        setSourceUrl(sourceFinal);
        setTranslatedUrl(translatedFinal);
        setTitle(pickDisplayTitle(payload.jobPayload as Record<string, unknown>, jobId));
        setJobPayload((payload.jobPayload as Record<string, unknown>) || null);
        setManifestPayload((payload.manifestPayload as Record<string, unknown>) || null);

        if (!sourceFinal && !translatedFinal) {
          setBoot({
            loading: false,
            percent: 100,
            text: READER_PROGRESS_COPY.failed,
            stage: "failed",
            failed: true,
          });
          postProgress({ percent: 100, text: READER_PROGRESS_COPY.failed, stage: "failed" });
          return;
        }

        // URLs 已解析：分别独立加载原文与译文，不因单侧失败封住另一侧
        setAssetsReady(true);
        if (sourceFinal) {
          void fetchPane("source", sourceFinal);
        }
        if (translatedFinal) {
          void fetchPane("translated", translatedFinal);
        }
      } catch (err) {
        if (cancelled) return;
        const text = err instanceof Error ? err.message : READER_PROGRESS_COPY.failed;
        setBoot({
          loading: false,
          percent: 100,
          text,
          stage: "failed",
          failed: true,
        });
        postProgress({ percent: 100, text, stage: "failed" });
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [jobId, documentId, sourceOnly, fetchPane]);

  const download = useMemo<ReaderDownloadContext>(
    () => ({
      fetchProtected: defaultReaderDataPort.fetchProtected,
      jobId,
      jobPayload,
      manifestPayload,
      sourceUrl,
      translatedUrl,
      sourceOnly,
    }),
    [jobId, jobPayload, manifestPayload, sourceUrl, translatedUrl, sourceOnly],
  );

  return {
    jobId,
    documentId,
    sourceOnly,
    mode,
    setMode,
    sourceUrl,
    translatedUrl,
    sourceFile,
    translatedFile,
    sourceState,
    translatedState,
    retryPane,
    assetsReady,
    boot,
    title,
    download,
  };
}
