type KeyEntry = { fingerprint: string; key: string; createdAt: number };

const STORAGE_PREFIX = "retainpdf.idempotency.v1:";
const memoryEntries = new Map<string, KeyEntry>();
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

function stableValue(value: any): any {
  if (Array.isArray(value)) return value.map(stableValue);
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.keys(value).sort().map((key) => [key, stableValue(value[key])]),
    );
  }
  return value;
}

async function fingerprint(payload: unknown): Promise<string> {
  const canonical = JSON.stringify(stableValue(payload ?? {}));
  const encoder = new TextEncoder();
  if (globalThis.crypto?.subtle) {
    const digest = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", encoder.encode(canonical)));
    return [...digest].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }
  // Storage only needs a payload discriminator; the server independently checks
  // the full SHA-256 request hash before replaying any response.
  let hash = 2166136261;
  for (const byte of encoder.encode(canonical)) {
    hash = Math.imul(hash ^ byte, 16777619) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}

function storageKey(scope: string): string {
  return `${STORAGE_PREFIX}${scope}`;
}

function readEntry(scope: string): KeyEntry | null {
  let entry = memoryEntries.get(scope) || null;
  try {
    const raw = globalThis.sessionStorage?.getItem(storageKey(scope));
    if (raw) entry = JSON.parse(raw) as KeyEntry;
  } catch {
    // Storage may be unavailable in private or embedded browser contexts.
  }
  if (entry && Date.now() - entry.createdAt > MAX_AGE_MS) {
    clearIdempotencyKey(scope);
    return null;
  }
  return entry;
}

function createKey(): string {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  const bytes = new Uint8Array(16);
  globalThis.crypto?.getRandomValues?.(bytes);
  if (bytes.some(Boolean)) {
    return [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("");
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

export async function getIdempotencyKey(scope: string, payload: unknown): Promise<string> {
  const normalizedScope = `${scope || "job-action"}`;
  const requestFingerprint = await fingerprint(payload);
  const existing = readEntry(normalizedScope);
  if (existing?.fingerprint === requestFingerprint) return existing.key;

  const entry = { fingerprint: requestFingerprint, key: createKey(), createdAt: Date.now() };
  memoryEntries.set(normalizedScope, entry);
  try {
    globalThis.sessionStorage?.setItem(storageKey(normalizedScope), JSON.stringify(entry));
  } catch {
    // Keep the in-memory key for this page session.
  }
  return entry.key;
}

export function clearIdempotencyKey(scope: string): void {
  memoryEntries.delete(`${scope || "job-action"}`);
  try {
    globalThis.sessionStorage?.removeItem(storageKey(`${scope || "job-action"}`));
  } catch {
    // No-op when storage is unavailable.
  }
}

export async function withIdempotencyKey(
  headers: HeadersInit | undefined,
  scope: string,
  payload: unknown,
): Promise<Headers> {
  const result = new Headers(headers);
  if (!result.has("Idempotency-Key")) {
    result.set("Idempotency-Key", await getIdempotencyKey(scope, payload));
  }
  return result;
}
