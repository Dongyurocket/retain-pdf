import type { McpIntegrationInfo, McpSkillMetadata } from "../../composition/external.js";

export type McpClientTemplate = "antigravity" | "claude" | "codex" | "cursor";
export type McpPermissionProfile = "full" | "standard" | "readonly";
export type McpTransportMode = "bundled_node" | "python";

export interface McpConfigBuildInput {
  client: McpClientTemplate;
  profile: McpPermissionProfile;
  allowRawApi: boolean;
  desktopInfo: McpIntegrationInfo | null;
  apiBaseFallback?: string;
}

export interface BuiltMcpClientConfig {
  mode: McpTransportMode;
  language: "json" | "toml" | "shell";
  content: string;
  hint: string;
  command: string;
  args: string[];
  env: Record<string, string>;
}

export interface DisplaySkillItem {
  id: string;
  title: string;
  summary: string;
}

export const MCP_CLIENT_CHOICES: readonly (readonly [McpClientTemplate, string])[] = [
  ["antigravity", "Antigravity / 通用 MCP"],
  ["claude", "Claude Code"],
  ["codex", "Codex (TOML)"],
  ["cursor", "Cursor / Proma"],
];

export const MCP_PROFILE_CHOICES: readonly (readonly [McpPermissionProfile, string])[] = [
  ["full", "全权限模式（推荐，删除需二次确认）"],
  ["standard", "标准协作模式（禁用删除）"],
  ["readonly", "只读审计模式"],
];

export const BUILTIN_SKILLS_DISPLAY: readonly DisplaySkillItem[] = [
  {
    id: "retainpdf-translate",
    title: "全流程翻译",
    summary: "端到端翻译论文、书籍与扫描件，支持术语表、批量提交、排版引擎切换及双语对照导出。",
  },
  {
    id: "retainpdf-quality-and-rerender",
    title: "质量修复与原地重渲染",
    summary: "按阶段诊断失败或译文瑕疵，支持单块重放、跳过缓存重翻、零成本原地重渲染与页级预览核验。",
  },
  {
    id: "retainpdf-library-and-qa",
    title: "文献检索与多轮问答",
    summary: "跨书全文检索、分段读取双语对照与坐标，整理合集标签与摘录，并支持带引用锚点的多轮问答。",
  },
  {
    id: "retainpdf-ops-and-glossary",
    title: "术语表与运维",
    summary: "维护术语表导入导出、独立 OCR 提取、供应商凭证校验、按需安装可选组件及确认门控清理。",
  },
];

const BUILTIN_SKILLS_MAP = new Map(BUILTIN_SKILLS_DISPLAY.map((item) => [item.id, item]));
const DEFAULT_PYTHON_PLACEHOLDER = "<RetainPDF 仓库路径>/mcp/retainpdf_mcp.py";
const DEFAULT_LOCAL_API_BASE = "http://127.0.0.1:41000";

function buildCliFlags(profile: McpPermissionProfile, allowRawApi: boolean): string[] {
  const flags: string[] = [];
  if (profile !== "full") {
    flags.push("--permission-profile", profile);
  } else if (allowRawApi) {
    flags.push("--allow-raw-api");
  }
  return flags;
}

function quoteShellArg(arg: string): string {
  if (/^[A-Za-z0-9_./:=-]+$/.test(arg)) {
    return arg;
  }
  const escaped = arg.replace(/"/g, '\\"');
  return `"${escaped}"`;
}

function buildJsonSnippet(command: string, args: string[], env: Record<string, string>): string {
  const serverEntry: Record<string, unknown> = {
    command,
    args,
  };
  if (Object.keys(env).length > 0) {
    serverEntry.env = env;
  }
  return JSON.stringify(
    {
      mcpServers: {
        retainpdf: serverEntry,
      },
    },
    null,
    2,
  );
}

function buildCodexTomlSnippet(command: string, args: string[], env: Record<string, string>): string {
  const lines = [
    "[mcp_servers.retainpdf]",
    `command = ${JSON.stringify(command)}`,
    `args = [${args.map((arg) => JSON.stringify(arg)).join(", ")}]`,
  ];
  const envEntries = Object.entries(env);
  if (envEntries.length > 0) {
    lines.push("", "[mcp_servers.retainpdf.env]");
    for (const [key, value] of envEntries) {
      lines.push(`${key} = ${JSON.stringify(value)}`);
    }
  }
  return lines.join("\n");
}

function buildClaudeCliSnippet(command: string, args: string[], env: Record<string, string>): string {
  const envFlags = Object.entries(env).map(
    ([key, value]) => `-e ${quoteShellArg(`${key}=${value}`)}`,
  );
  const parts = [
    "claude mcp add",
    ...envFlags,
    "retainpdf --",
    quoteShellArg(command),
    ...args.map(quoteShellArg),
  ];
  return parts.join(" ");
}

export function buildMcpClientConfig(input: McpConfigBuildInput): BuiltMcpClientConfig {
  const profile: McpPermissionProfile =
    input.profile === "standard" || input.profile === "readonly" ? input.profile : "full";
  const effectiveAllowRawApi = profile === "full" && Boolean(input.allowRawApi);
  const flags = buildCliFlags(profile, effectiveAllowRawApi);
  const desktopInfo = input.desktopInfo;
  const useBundledNode = Boolean(
    desktopInfo?.nodeServerReady && desktopInfo.nodeServerPath && desktopInfo.executablePath,
  );

  let mode: McpTransportMode;
  let command: string;
  let args: string[];
  const env: Record<string, string> = {};

  if (useBundledNode && desktopInfo) {
    mode = "bundled_node";
    command = desktopInfo.executablePath;
    args = [desktopInfo.nodeServerPath, ...flags];
    env.ELECTRON_RUN_AS_NODE = "1";
  } else {
    mode = "python";
    command = "python";
    const scriptPath = desktopInfo?.pythonServerPath || DEFAULT_PYTHON_PLACEHOLDER;
    args = [scriptPath, ...flags];
    const fallbackBase = String(input.apiBaseFallback || "").trim().replace(/\/+$/, "");
    if (!desktopInfo && fallbackBase && fallbackBase !== DEFAULT_LOCAL_API_BASE) {
      env.RETAINPDF_API_BASE = fallbackBase;
    }
  }

  switch (input.client) {
    case "claude":
      return {
        mode,
        language: "shell",
        content: buildClaudeCliSnippet(command, args, env),
        hint: "在终端运行上述命令即可将 RetainPDF 注册到 Claude Code。",
        command,
        args,
        env,
      };
    case "codex":
      return {
        mode,
        language: "toml",
        content: buildCodexTomlSnippet(command, args, env),
        hint: "将上方配置追加到 ~/.codex/config.toml 中即可启用。",
        command,
        args,
        env,
      };
    case "cursor":
      return {
        mode,
        language: "json",
        content: buildJsonSnippet(command, args, env),
        hint: "粘贴到 Cursor（.cursor/mcp.json）或 Proma 的 MCP 服务器配置中。",
        command,
        args,
        env,
      };
    case "antigravity":
    default:
      return {
        mode,
        language: "json",
        content: buildJsonSnippet(command, args, env),
        hint: "粘贴到 Antigravity 或其他兼容标准 MCP JSON 的客户端配置中。",
        command,
        args,
        env,
      };
  }
}

export function resolveDisplaySkills(
  desktopInfo: McpIntegrationInfo | null,
): DisplaySkillItem[] {
  const source: McpSkillMetadata[] =
    desktopInfo && Array.isArray(desktopInfo.skills) && desktopInfo.skills.length > 0
      ? desktopInfo.skills
      : [];
  if (source.length === 0) {
    return [...BUILTIN_SKILLS_DISPLAY];
  }
  return source.map((skill) => {
    const builtin = BUILTIN_SKILLS_MAP.get(skill.id);
    if (builtin) {
      return builtin;
    }
    return {
      id: skill.id,
      title: skill.title || skill.id,
      summary: (skill.description || "").replace(/[a-z]+_[a-z0-9_]+/g, "").replace(/\s{2,}/g, " ").trim(),
    };
  });
}
