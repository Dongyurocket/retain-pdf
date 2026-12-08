import test from "node:test";
import assert from "node:assert/strict";
import {
  clearIdempotencyKey,
  getIdempotencyKey,
  withIdempotencyKey,
} from "../src/js/api/idempotency.ts";
import { submitJobRequest } from "../src/js/api/jobs-submit.ts";

test("idempotency helper reuses a key for the same logical request and rotates changed payloads", async () => {
  clearIdempotencyKey("submit-test");
  const first = await getIdempotencyKey("submit-test", { source: { upload_id: "u1" }, workflow: "book" });
  const retried = await getIdempotencyKey("submit-test", { workflow: "book", source: { upload_id: "u1" } });
  const changed = await getIdempotencyKey("submit-test", { workflow: "book", source: { upload_id: "u2" } });
  assert.equal(retried, first);
  assert.notEqual(changed, first);
  clearIdempotencyKey("submit-test");
});

test("caller-supplied Idempotency-Key is preserved", async () => {
  const headers = await withIdempotencyKey(
    { "Idempotency-Key": "caller-key" },
    "caller-supplied",
    { workflow: "book" },
  );
  assert.equal(headers.get("idempotency-key"), "caller-key");
});

test("session storage keeps only a payload fingerprint, not request contents", async () => {
  const originalStorage = globalThis.sessionStorage;
  const records = new Map();
  globalThis.sessionStorage = {
    getItem: (key) => records.get(key) || null,
    setItem: (key, value) => records.set(key, value),
    removeItem: (key) => records.delete(key),
  };
  try {
    clearIdempotencyKey("credential-payload");
    await getIdempotencyKey("credential-payload", { api_key: "sensitive-test-token" });
    const stored = [...records.values()].join("\n");
    assert.doesNotMatch(stored, /sensitive-test-token/);
  } finally {
    clearIdempotencyKey("credential-payload");
    if (originalStorage === undefined) delete globalThis.sessionStorage;
    else globalThis.sessionStorage = originalStorage;
  }
});

test("job submit sends a stable key across retries and clears it after success", async () => {
  const originalFetch = globalThis.fetch;
  const originalWindow = globalThis.window;
  globalThis.window = {
    location: {
      search: "",
      protocol: "http:",
      hostname: "localhost",
      origin: "http://localhost",
      href: "http://localhost/",
    },
  };
  const requests = [];
  let count = 0;
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options });
    count += 1;
    if (count === 1) {
      return new Response(JSON.stringify({ code: 40900, message: "temporary", error: { code: "temporary", details: {} } }), {
        status: 409,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(JSON.stringify({ code: 0, data: { job_id: "job-1" } }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  const payload = { workflow: "book", source: { upload_id: "upload-1" } };
  try {
    await assert.rejects(submitJobRequest("/api/v1", payload), /409/);
    const firstKey = new Headers(requests[0].options.headers).get("Idempotency-Key");
    const result = await submitJobRequest("/api/v1", payload);
    const secondKey = new Headers(requests[1].options.headers).get("Idempotency-Key");
    assert.equal(firstKey, secondKey);
    assert.equal(result.job_id, "job-1");

    await submitJobRequest("/api/v1", payload);
    const afterSuccessKey = new Headers(requests[2].options.headers).get("Idempotency-Key");
    assert.notEqual(afterSuccessKey, firstKey);

    await submitJobRequest("/api/v1", payload, {
      headers: { "Idempotency-Key": "caller-supplied-key" },
    });
    assert.equal(
      new Headers(requests[3].options.headers).get("Idempotency-Key"),
      "caller-supplied-key",
    );
  } finally {
    globalThis.fetch = originalFetch;
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  }
});
