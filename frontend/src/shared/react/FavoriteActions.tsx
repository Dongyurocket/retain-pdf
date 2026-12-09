import { useState } from "react";

/** Shared server favorite editing UI; each page supplies its API gateway. */
export function FavoriteActions({ note = "", onSave, onDelete }: {
  note?: string; onSave: (note: string) => Promise<unknown>; onDelete: () => Promise<unknown>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(note);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function perform(action: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await action(); setEditing(false); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "收藏操作失败"); }
    finally { setBusy(false); }
  }
  return <div className="favorite-actions">
    {editing ? <>
      <label>收藏备注<textarea aria-label="收藏备注" value={draft} disabled={busy} onChange={(event) => setDraft(event.target.value)} /></label>
      <button type="button" className="app-button secondary" disabled={busy} onClick={() => perform(() => onSave(draft))}>保存备注</button>
      <button type="button" className="app-button secondary" disabled={busy} onClick={() => setEditing(false)}>取消编辑</button>
    </> : <button type="button" className="app-button secondary" disabled={busy} onClick={() => { setDraft(note); setEditing(true); }}>编辑备注</button>}
    <button type="button" className="app-button secondary" disabled={busy} onClick={() => perform(onDelete)}>删除收藏</button>
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}
