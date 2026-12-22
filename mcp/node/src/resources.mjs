/**
 * Read-only MCP Resources for RetainPDF capabilities, glossaries, job summaries, and document overviews.
 * Mirrors mcp/retainpdf_mcp/resources.py 100%.
 */

import { encodePathSegment } from "./client.mjs";
import { compactJobView } from "./helpers.mjs";

function dumpJson(data) {
  return JSON.stringify(data, null, 2);
}

export function registerResources(server, client) {
  server.addResource({
    uri: "retainpdf://capabilities",
    name: "retainpdf-capabilities",
    description:
      "Snapshot of local RetainPDF capabilities, desktop credential readiness, provider limits, and runtime assets.",
    mimeType: "application/json",
    handler: async () => {
      const data = await client.getCapabilities({ refresh: false });
      return dumpJson(data);
    },
  });

  server.addResource({
    uri: "retainpdf://glossaries",
    name: "retainpdf-glossaries",
    description: "Index of translation glossaries stored in the local RetainPDF service.",
    mimeType: "application/json",
    handler: async () => {
      const data = await client.json("GET", "/api/v1/glossaries");
      return dumpJson(data);
    },
  });

  server.addResourceTemplate({
    uriTemplate: "retainpdf://jobs/{job_id}/summary",
    name: "retainpdf-job-summary",
    description:
      "Compact status, stage progress, failure diagnostic, and artifact readiness summary for one job.",
    mimeType: "application/json",
    handler: async ({ job_id }) => {
      const detail = await client.json(
        "GET",
        `/api/v1/jobs/${encodePathSegment(String(job_id || "").trim())}`,
      );
      return dumpJson(compactJobView(detail));
    },
  });

  server.addResourceTemplate({
    uriTemplate: "retainpdf://documents/{document_id}/overview",
    name: "retainpdf-document-overview",
    description: "Document metadata, tags, reading status, active_job_id, and favorites count.",
    mimeType: "application/json",
    handler: async ({ document_id }) => {
      const normId = String(document_id || "").trim();
      const doc = await client.json("GET", `/api/v1/documents/${encodePathSegment(normId)}`);
      let favoritesCount = 0;
      try {
        const favs = await client.json("GET", "/api/v1/favorites", {
          params: { document_id: normId },
        });
        if (favs && typeof favs === "object" && Array.isArray(favs.favorites)) {
          favoritesCount = favs.favorites.length;
        }
      } catch {
        // Best-effort favorites count.
      }
      return dumpJson({
        document: doc,
        favorites_count: favoritesCount,
      });
    },
  });
}
