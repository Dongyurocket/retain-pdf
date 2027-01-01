// 详情：拉 document 全文、标题/标签编辑、阅读状态、合集、删除。

import { useEffect, useMemo, useState } from "react";
import {
  fetchDocument,
  API_PREFIX,
} from "../../../composition/external.js";

function parseAuthors(authorsJson) {
  try {
    const parsed = JSON.parse(`${authorsJson || "[]"}`);
    return Array.isArray(parsed) ? parsed.map((a) => `${a}`).filter(Boolean) : [];
  } catch {
    return [];
  }
}

/**
 * @param {object} options
 * @param {boolean} options.open
 * @param {string} options.documentId
 * @param {object} options.item live item
 * @param {object} options.actions library.actions
 * @param {object} [options.collectionsCtl]
 * @param {object} [options.collectionsReload]
 * @param {() => void} options.onClose
 */
export function useBookDetailDocument({
  open,
  documentId,
  item,
  actions,
  collectionsCtl,
  collectionsReload,
  onClose,
}) {
  const [doc, setDoc] = useState(null);
  const [readingStatus, setReadingStatus] = useState("unread");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [editing, setEditing] = useState(false);
  const [titleText, setTitleText] = useState("");
  const [tagsText, setTagsText] = useState("");
  const [tags, setTags] = useState([]);
  const [collections, setCollections] = useState([]);
  const [collectionsBusy, setCollectionsBusy] = useState("");

  useEffect(() => {
    if (!open || !documentId) {
      setDoc(null);
      setError("");
      setConfirmingDelete(false);
      setEditing(false);
      setBusy("");
      setCollections([]);
      return undefined;
    }
    let cancelled = false;
    const initialTags = Array.isArray(item.tags) ? item.tags : [];
    setReadingStatus(item.reading_status || "unread");
    setTitleText(item.title || item.display_name || "");
    setTags(initialTags);
    setTagsText(initialTags.join("、"));
    fetchDocument(API_PREFIX, documentId)
      .then((full) => {
        if (cancelled) return;
        const detail = full as {
          reading_status?: string;
          title?: string;
          source_filename?: string;
          tags?: string[];
        };
        setDoc(full);
        setReadingStatus(detail.reading_status || "unread");
        setTitleText(detail.title || detail.source_filename || "");
        const fullTags = Array.isArray(detail.tags) ? detail.tags : [];
        setTags(fullTags);
        setTagsText(fullTags.join("、"));
      })
      .catch(() => {});
    // RetainPDF Lite 已退役合集端点（410 Gone），不再在打开书籍详情时请求 listCollections()
    setCollections([]);
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, documentId]);

  const authors = useMemo(() => parseAuthors(doc?.authors_json), [doc?.authors_json]);
  const pageCount = doc?.page_count || item.page_count || 0;
  const memberCollections = collections.filter((c) => c.member).map((c) => c.name);

  async function withBusy(key, fn, failMessage, options: { rethrow?: boolean } = {}) {
    setBusy(key);
    setError("");
    try {
      await fn();
    } catch (err) {
      setError(err?.message || failMessage);
      if (options.rethrow) {
        throw err;
      }
    } finally {
      setBusy("");
    }
  }

  async function handleReadingStatus(value) {
    if (value === readingStatus || busy) return;
    const previous = readingStatus;
    setReadingStatus(value);
    try {
      await withBusy(
        "reading",
        () => actions.updateDocument(documentId, { reading_status: value }),
        "更新阅读状态失败",
        { rethrow: true },
      );
    } catch {
      setReadingStatus(previous);
    }
  }

  function startEdit() {
    setTitleText(doc?.title || item.title || item.display_name || "");
    setTagsText((tags || []).join("、"));
    setEditing(true);
  }

  async function handleSaveEdit() {
    const nextTags = tagsText
      .split(/[，,、\s]+/)
      .map((t) => t.trim())
      .filter(Boolean);
    const nextTitle = titleText.trim();
    await withBusy(
      "meta",
      async () => {
        const updated = await actions.updateDocument(documentId, {
          title: nextTitle || undefined,
          tags: nextTags,
        });
        if (updated) setDoc(updated);
        setTags(nextTags);
        setEditing(false);
      },
      "保存失败",
    );
  }

  async function handleDelete() {
    if (!confirmingDelete) {
      setConfirmingDelete(true);
      return;
    }
    await withBusy(
      "delete",
      async () => {
        await actions.deleteDocument(documentId);
        onClose?.();
      },
      "删除失败",
    );
  }

  async function toggleCollection(collectionId, nextMember) {
    if (!collectionsCtl || collectionsBusy) return;
    setCollectionsBusy(collectionId);
    setError("");
    try {
      if (nextMember) await collectionsCtl.addDocuments(collectionId, [documentId]);
      else await collectionsCtl.removeDocument(collectionId, documentId);
      setCollections((prev) =>
        prev.map((c) =>
          c.collection_id === collectionId ? { ...c, member: nextMember } : c,
        ),
      );
      collectionsReload?.actions.bump();
    } catch (err) {
      setError(err?.message || "更新合集失败");
    } finally {
      setCollectionsBusy("");
    }
  }

  return {
    doc,
    setDoc,
    authors,
    pageCount,
    readingStatus,
    busy,
    setBusy,
    error,
    setError,
    withBusy,
    confirmingDelete,
    editing,
    titleText,
    tagsText,
    tags,
    setTitleText,
    setTagsText,
    collections,
    collectionsBusy,
    memberCollections,
    startEdit,
    handleSaveEdit,
    handleReadingStatus,
    handleDelete,
    toggleCollection,
    setEditing,
  };
}
