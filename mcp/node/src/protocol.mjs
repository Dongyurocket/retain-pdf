/**
 * Zero-dependency MCP JSON-RPC 2.0 Server & stdio transport.
 * Supports protocol versions 2024-11-05, 2025-03-26, and 2025-06-18.
 */

import readline from "node:readline";
import { logStderr, redactText } from "./config.mjs";

export const SUPPORTED_PROTOCOL_VERSIONS = Object.freeze([
  "2024-11-05",
  "2025-03-26",
  "2025-06-18",
]);
export const LATEST_PROTOCOL_VERSION = "2025-06-18";

function compileUriTemplate(uriTemplate) {
  const paramNames = [];
  const escaped = uriTemplate.replace(/[.*+?^${}()|[\]\\]/g, (ch) => {
    if (ch === "{" || ch === "}") {
      return ch;
    }
    return `\\${ch}`;
  });
  const regexStr = escaped.replace(/\{([A-Za-z0-9_]+)\}/g, (_, name) => {
    paramNames.push(name);
    return "([^/]+)";
  });
  return {
    regex: new RegExp(`^${regexStr}$`),
    paramNames,
  };
}

export class McpServer {
  constructor({ name = "retain-pdf", version = "2.0.0", instructions = "", getSecrets = () => [] } = {}) {
    this.name = name;
    this.version = version;
    this.instructions = instructions;
    this._getSecrets = getSecrets;
    this._tools = new Map();
    this._resources = new Map();
    this._resourceTemplates = [];
    this._prompts = new Map();
    this._sendNotification = null;
  }

  addTool({ name, description, inputSchema, annotations, handler }) {
    this._tools.set(name, {
      name,
      description: String(description || ""),
      inputSchema: inputSchema || { type: "object", properties: {} },
      annotations: annotations || {},
      handler,
    });
  }

  addResource({ uri, name, description, mimeType = "application/json", handler }) {
    this._resources.set(uri, {
      uri,
      name: String(name || uri),
      description: String(description || ""),
      mimeType,
      handler,
    });
  }

  addResourceTemplate({ uriTemplate, name, description, mimeType = "application/json", handler }) {
    const compiled = compileUriTemplate(uriTemplate);
    this._resourceTemplates.push({
      uriTemplate,
      name: String(name || uriTemplate),
      description: String(description || ""),
      mimeType,
      regex: compiled.regex,
      paramNames: compiled.paramNames,
      handler,
    });
  }

  addPrompt({ name, description, arguments: args = [], handler }) {
    this._prompts.set(name, {
      name,
      description: String(description || ""),
      arguments: args,
      handler,
    });
  }

  listTools() {
    return [...this._tools.values()].map((t) => ({
      name: t.name,
      description: t.description,
      inputSchema: t.inputSchema,
      annotations: t.annotations,
    }));
  }

  listResources() {
    return [...this._resources.values()].map((r) => ({
      uri: r.uri,
      name: r.name,
      description: r.description,
      mimeType: r.mimeType,
    }));
  }

  listResourceTemplates() {
    return this._resourceTemplates.map((t) => ({
      uriTemplate: t.uriTemplate,
      name: t.name,
      description: t.description,
      mimeType: t.mimeType,
    }));
  }

  listPrompts() {
    return [...this._prompts.values()].map((p) => ({
      name: p.name,
      description: p.description,
      arguments: p.arguments,
    }));
  }

  _formatErrorMessage(err) {
    const secrets = typeof this._getSecrets === "function" ? this._getSecrets() : [];
    const raw =
      err && typeof err.message === "string" && err.message.trim()
        ? err.message
        : String(err || "Unknown error");
    return redactText(raw, secrets);
  }

  async callTool(name, args = {}, { progressToken = undefined } = {}) {
    const tool = this._tools.get(name);
    if (!tool) {
      return {
        content: [{ type: "text", text: `Unknown or disabled tool: ${name}` }],
        isError: true,
      };
    }

    const ctx =
      progressToken !== undefined && typeof this._sendNotification === "function"
        ? {
            reportProgress: async ({ progress, total = 100, message = "" }) => {
              this._sendNotification("notifications/progress", {
                progressToken,
                progress,
                total,
                ...(message ? { message } : {}),
              });
            },
          }
        : null;

    try {
      const safeArgs = args && typeof args === "object" && !Array.isArray(args) ? args : {};
      const result = await tool.handler(safeArgs, ctx);
      const text =
        typeof result === "string" ? result : JSON.stringify(result, null, 2);
      return {
        content: [{ type: "text", text }],
      };
    } catch (err) {
      return {
        content: [{ type: "text", text: this._formatErrorMessage(err) }],
        isError: true,
      };
    }
  }

  async readResource(uri) {
    const targetUri = String(uri || "").trim();
    const direct = this._resources.get(targetUri);
    if (direct) {
      const text = await direct.handler();
      return {
        contents: [
          {
            uri: targetUri,
            mimeType: direct.mimeType,
            text: typeof text === "string" ? text : JSON.stringify(text, null, 2),
          },
        ],
      };
    }

    for (const tmpl of this._resourceTemplates) {
      const match = tmpl.regex.exec(targetUri);
      if (match) {
        const params = {};
        for (let i = 0; i < tmpl.paramNames.length; i += 1) {
          params[tmpl.paramNames[i]] = decodeURIComponent(match[i + 1]);
        }
        const text = await tmpl.handler(params);
        return {
          contents: [
            {
              uri: targetUri,
              mimeType: tmpl.mimeType,
              text: typeof text === "string" ? text : JSON.stringify(text, null, 2),
            },
          ],
        };
      }
    }

    const notFound = new Error(`Resource not found: ${targetUri}`);
    notFound.jsonRpcCode = -32002;
    throw notFound;
  }

  async getPrompt(name, args = {}) {
    const prompt = this._prompts.get(name);
    if (!prompt) {
      const notFound = new Error(`Unknown prompt: ${name}`);
      notFound.jsonRpcCode = -32602;
      throw notFound;
    }
    const safeArgs = args && typeof args === "object" && !Array.isArray(args) ? args : {};
    for (const argSpec of prompt.arguments || []) {
      if (argSpec.required && (safeArgs[argSpec.name] === undefined || safeArgs[argSpec.name] === null || String(safeArgs[argSpec.name]).trim() === "")) {
        const err = new Error(`Missing required prompt argument: ${argSpec.name}`);
        err.jsonRpcCode = -32602;
        throw err;
      }
    }
    const text = await prompt.handler(safeArgs);
    return {
      description: prompt.description,
      messages: [
        {
          role: "user",
          content: {
            type: "text",
            text: String(text),
          },
        },
      ],
    };
  }

  async handleMessage(msg) {
    if (!msg || typeof msg !== "object" || Array.isArray(msg)) {
      return {
        jsonrpc: "2.0",
        id: null,
        error: { code: -32600, message: "Invalid Request" },
      };
    }

    const { id, method, params } = msg;
    const isNotification = id === undefined;

    if (typeof method !== "string" || !method) {
      if (isNotification) {
        return null;
      }
      return {
        jsonrpc: "2.0",
        id,
        error: { code: -32600, message: "Invalid Request: missing method" },
      };
    }

    // Notifications produce no response.
    if (method === "notifications/initialized" || method === "notifications/cancelled" || method.startsWith("notifications/")) {
      return null;
    }

    try {
      let result;
      if (method === "initialize") {
        const requested = String(params?.protocolVersion || "").trim();
        const protocolVersion = SUPPORTED_PROTOCOL_VERSIONS.includes(requested)
          ? requested
          : LATEST_PROTOCOL_VERSION;
        result = {
          protocolVersion,
          capabilities: {
            tools: { listChanged: false },
            resources: { subscribe: false, listChanged: false },
            prompts: { listChanged: false },
          },
          serverInfo: {
            name: this.name,
            version: this.version,
          },
          instructions: this.instructions,
        };
      } else if (method === "ping") {
        result = {};
      } else if (method === "tools/list") {
        result = { tools: this.listTools() };
      } else if (method === "tools/call") {
        const toolName = String(params?.name || "");
        const toolArgs = params?.arguments || {};
        const progressToken = params?._meta?.progressToken;
        result = await this.callTool(toolName, toolArgs, { progressToken });
      } else if (method === "resources/list") {
        result = { resources: this.listResources() };
      } else if (method === "resources/templates/list") {
        result = { resourceTemplates: this.listResourceTemplates() };
      } else if (method === "resources/read") {
        result = await this.readResource(params?.uri);
      } else if (method === "prompts/list") {
        result = { prompts: this.listPrompts() };
      } else if (method === "prompts/get") {
        result = await this.getPrompt(String(params?.name || ""), params?.arguments || {});
      } else {
        if (isNotification) {
          return null;
        }
        return {
          jsonrpc: "2.0",
          id,
          error: { code: -32601, message: `Method not found: ${method}` },
        };
      }

      if (isNotification) {
        return null;
      }
      return {
        jsonrpc: "2.0",
        id,
        result,
      };
    } catch (err) {
      if (isNotification) {
        return null;
      }
      const code = Number.isInteger(err?.jsonRpcCode) ? err.jsonRpcCode : -32603;
      return {
        jsonrpc: "2.0",
        id,
        error: {
          code,
          message: this._formatErrorMessage(err),
        },
      };
    }
  }

  runStdio({ input = process.stdin, output = process.stdout } = {}) {
    const writeJson = (payload) => {
      try {
        output.write(`${JSON.stringify(payload)}\n`);
      } catch (err) {
        logStderr("ERROR", `Failed to write JSON-RPC response: ${err?.message || err}`);
      }
    };

    this._sendNotification = (method, params) => {
      writeJson({ jsonrpc: "2.0", method, params });
    };

    const rl = readline.createInterface({
      input,
      crlfDelay: Infinity,
      terminal: false,
    });

    let pending = 0;
    let stdinClosed = false;
    let resolveDone = null;
    const donePromise = new Promise((resolve) => {
      resolveDone = resolve;
    });

    const maybeFinish = () => {
      if (stdinClosed && pending === 0 && resolveDone) {
        resolveDone();
      }
    };

    rl.on("line", (line) => {
      const trimmed = line.trim();
      if (!trimmed) {
        return;
      }
      let parsed;
      try {
        parsed = JSON.parse(trimmed);
      } catch {
        writeJson({
          jsonrpc: "2.0",
          id: null,
          error: { code: -32700, message: "Parse error: invalid JSON" },
        });
        return;
      }

      pending += 1;
      Promise.resolve()
        .then(() => this.handleMessage(parsed))
        .then((response) => {
          if (response !== null && response !== undefined) {
            writeJson(response);
          }
        })
        .catch((err) => {
          if (parsed && parsed.id !== undefined) {
            writeJson({
              jsonrpc: "2.0",
              id: parsed.id,
              error: { code: -32603, message: this._formatErrorMessage(err) },
            });
          }
        })
        .finally(() => {
          pending -= 1;
          maybeFinish();
        });
    });

    rl.on("close", () => {
      stdinClosed = true;
      maybeFinish();
    });

    return donePromise;
  }
}
