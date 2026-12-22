/**
 * Domain E: Artifact manifest, streaming downloads, paginated Markdown, images, page previews, and reader regions.
 * Mirrors mcp/retainpdf_mcp/tools/artifacts.py 100%.
 */

import path from "node:path";

import { RetainPdfApiError, encodePathSegment } from "../client.mjs";
import { downloadJobArtifact, registerTool } from "../helpers.mjs";
import { PermissionTier, requirePermission } from "../permissions.mjs";

function validateRelativeAssetPath(rawPath) {
  const cleaned = String(rawPath || "").trim().replace(/^\/+/, "");
  if (!cleaned) {
    throw new RetainPdfApiError("image_path is required", { errorCode: "invalid_argument" });
  }
  if (cleaned.includes("\\") || cleaned.split("/").includes("..")) {
    throw new RetainPdfApiError("image_path must not contain '..' or backslashes", {
      errorCode: "invalid_path",
    });
  }
  return cleaned;
}

export function registerArtifactTools(server, client, registry) {
  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_artifacts_manifest",
      description:
        "List published artifacts and readiness state for a job (optionally with summary download links).",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          include_links: { type: "boolean", default: false },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, include_links = false } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_artifacts_manifest",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const encoded = encodePathSegment(normalizedJobId);
      if (!include_links) {
        return await client.json("GET", `/api/v1/jobs/${encoded}/artifacts-manifest`);
      }
      const [manifest, links] = await Promise.all([
        client.json("GET", `/api/v1/jobs/${encoded}/artifacts-manifest`),
        client.json("GET", `/api/v1/jobs/${encoded}/artifacts`),
      ]);
      return { job_id: normalizedJobId, manifest, artifacts: links };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_download_artifact",
      description:
        "Download a job artifact to local disk and return {job_id, artifact, path, bytes, sha256}. artifact supports: 'pdf', 'side-by-side', 'markdown', 'download' (zip bundle), 'normalized-document', 'normalization-report', 'cover', 'thumbnail', or any artifact_key.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          artifact: { type: "string", default: "download" },
          output_path: { type: "string", default: "" },
          include_job_dir: { type: "boolean", default: false },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, artifact = "download", output_path = "", include_job_dir = false } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_download_artifact",
      );
      return await downloadJobArtifact(client, job_id, artifact, output_path, {
        includeJobDir: Boolean(include_job_dir),
      });
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_read_markdown",
      description:
        "Read translated Markdown for a completed job with offset_chars chunking and optional image manifest.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          offset_chars: { type: "integer", default: 0 },
          max_chars: { type: "integer", default: 50000 },
          include_images_manifest: { type: "boolean", default: false },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({
      job_id,
      offset_chars = 0,
      max_chars = 50000,
      include_images_manifest = false,
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_read_markdown",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const encoded = encodePathSegment(normalizedJobId);
      const start = Math.max(0, Math.trunc(Number(offset_chars)));
      const limit = Math.max(1, Math.min(Math.trunc(Number(max_chars)), 500000));

      let text = "";
      let images = null;
      if (include_images_manifest) {
        const doc = await client.json("GET", `/api/v1/jobs/${encoded}/markdown/document`);
        text = doc && typeof doc === "object" ? String(doc.content || "") : "";
        images = doc && typeof doc === "object" && Array.isArray(doc.images) ? doc.images : [];
      } else {
        const response = await client.request("GET", `/api/v1/jobs/${encoded}/markdown`, {
          params: { raw: "true" },
        });
        if (response.status >= 400) {
          await client.unwrap(response);
        }
        text = await response.text();
      }

      const chunk = text.slice(start, start + limit);
      const totalChars = text.length;
      const nextOffset = start + chunk.length;
      const hasMore = nextOffset < totalChars;
      const result = {
        job_id: normalizedJobId,
        content: chunk,
        offset_chars: start,
        returned_chars: chunk.length,
        next_offset_chars: hasMore ? nextOffset : null,
        has_more: hasMore,
        truncated: hasMore,
        characters: totalChars,
      };
      if (include_images_manifest) {
        result.images = images || [];
        result.image_count = (images || []).length;
      }
      return result;
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_download_markdown_image",
      description:
        "Download an image referenced in translated Markdown to local disk for multimodal inspection.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          image_path: { type: "string" },
          output_path: { type: "string", default: "" },
        },
        required: ["job_id", "image_path"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, image_path, output_path = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_download_markdown_image",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const relPath = validateRelativeAssetPath(image_path);
      const encodedRel = relPath
        .split("/")
        .map((seg) => encodeURIComponent(seg))
        .join("/");
      const fileName = path.posix.basename(relPath) || "image.png";
      const dl = await client.downloadStream(
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/markdown/images/${encodedRel}`,
        {
          outputPath: output_path,
          defaultFilename: `${normalizedJobId}-img-${fileName}`,
        },
      );
      return { job_id: normalizedJobId, image_path: relPath, ...dl };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_render_page_preview",
      description:
        "Render a JPEG preview of one source or translated PDF page to disk for visual layout QA.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          page: { type: "integer" },
          kind: { type: "string", default: "translated" },
          width: { type: ["integer", "null"], default: null },
          dpi: { type: ["integer", "null"], default: null },
          output_path: { type: "string", default: "" },
        },
        required: ["job_id", "page"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({ job_id, page, kind = "translated", width = null, dpi = null, output_path = "" } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_render_page_preview",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const pageNum = Math.trunc(Number(page));
      if (!Number.isFinite(pageNum) || pageNum < 1) {
        throw new RetainPdfApiError("page must be >= 1", { errorCode: "invalid_argument" });
      }
      const normKind = String(kind || "translated").trim().toLowerCase();
      if (normKind !== "source" && normKind !== "translated") {
        throw new RetainPdfApiError(
          `kind must be 'source' or 'translated', got '${kind}'`,
          { errorCode: "invalid_argument" },
        );
      }
      const params = { kind: normKind };
      if (width !== null && width !== undefined && Math.trunc(Number(width)) > 0) {
        params.width = Math.trunc(Number(width));
      }
      if (dpi !== null && dpi !== undefined && Math.trunc(Number(dpi)) > 0) {
        params.dpi = Math.trunc(Number(dpi));
      }

      const dl = await client.downloadStream(
        `/api/v1/jobs/${encodePathSegment(normalizedJobId)}/preview/pages/${pageNum}`,
        {
          outputPath: output_path,
          defaultFilename: `${normalizedJobId}-page-${pageNum}-${normKind}.jpg`,
          params,
        },
      );
      return { job_id: normalizedJobId, page: pageNum, kind: normKind, ...dl };
    },
  );

  registerTool(
    server,
    client,
    registry,
    {
      name: "retainpdf_get_reader_regions",
      description:
        "Read source/translated aligned blocks and PDF bbox coordinates with page range and pagination.",
      inputSchema: {
        type: "object",
        properties: {
          job_id: { type: "string" },
          page_start: { type: ["integer", "null"], default: null },
          page_end: { type: ["integer", "null"], default: null },
          limit: { type: "integer", default: 100 },
          offset: { type: "integer", default: 0 },
          include_metadata: { type: "boolean", default: true },
        },
        required: ["job_id"],
      },
      tier: PermissionTier.READ,
      readOnly: true,
      idempotent: true,
    },
    async ({
      job_id,
      page_start = null,
      page_end = null,
      limit = 100,
      offset = 0,
      include_metadata = true,
    } = {}) => {
      requirePermission(
        client.getSettings().permissionProfile,
        PermissionTier.READ,
        "retainpdf_get_reader_regions",
      );
      const normalizedJobId = String(job_id || "").trim();
      if (!normalizedJobId) {
        throw new RetainPdfApiError("job_id is required", { errorCode: "invalid_argument" });
      }
      const encoded = encodePathSegment(normalizedJobId);

      let regionsData;
      let metadataData = null;
      if (include_metadata) {
        [regionsData, metadataData] = await Promise.all([
          client.json("GET", `/api/v1/jobs/${encoded}/reader/regions`),
          client.json("GET", `/api/v1/jobs/${encoded}/reader/metadata`),
        ]);
      } else {
        regionsData = await client.json("GET", `/api/v1/jobs/${encoded}/reader/regions`);
      }

      const allItems =
        regionsData && typeof regionsData === "object" && Array.isArray(regionsData.items)
          ? regionsData.items
          : [];

      const itemPage = (item) => {
        if (!item || typeof item !== "object") {
          return null;
        }
        for (const side of ["source", "translated"]) {
          const box = item[side];
          if (box && typeof box === "object" && Number.isInteger(box.page)) {
            return box.page;
          }
        }
        return null;
      };

      const filtered = [];
      for (const item of allItems) {
        const pg = itemPage(item);
        if (page_start !== null && page_start !== undefined && (pg === null || pg < Math.trunc(Number(page_start)))) {
          continue;
        }
        if (page_end !== null && page_end !== undefined && (pg === null || pg > Math.trunc(Number(page_end)))) {
          continue;
        }
        filtered.push(item);
      }

      const startIdx = Math.max(0, Math.trunc(Number(offset)));
      const pageLimit = Math.max(1, Math.min(Math.trunc(Number(limit)), 500));
      const sliced = filtered.slice(startIdx, startIdx + pageLimit);
      const hasMore = startIdx + sliced.length < filtered.length;

      const result = {
        job_id: normalizedJobId,
        total: allItems.length,
        filtered_total: filtered.length,
        offset: startIdx,
        limit: pageLimit,
        has_more: hasMore,
        items: sliced,
      };
      if (page_start !== null && page_start !== undefined) {
        result.page_start = Math.trunc(Number(page_start));
      }
      if (page_end !== null && page_end !== undefined) {
        result.page_end = Math.trunc(Number(page_end));
      }
      if (include_metadata) {
        result.metadata = metadataData;
      }
      return result;
    },
  );
}
