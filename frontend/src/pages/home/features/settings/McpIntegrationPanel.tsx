import { useCallback, useEffect, useMemo, useState } from "react";
import {
  apiBase,
  getDesktopMcpIntegrationInfo,
  hasDesktopMcpBridge,
  installDesktopMcpSkills,
  openDesktopSkillsDirectory,
  type Capabilities,
  type McpIntegrationInfo,
  type McpSkillsInstallTarget,
} from "../../composition/external.js";
import { SelectField, SettingAlert, SettingSection, ToggleField } from "./OptionFields.jsx";
import { useCapabilities } from "./use-capabilities.js";
import {
  buildMcpClientConfig,
  MCP_CLIENT_CHOICES,
  MCP_PROFILE_CHOICES,
  resolveDisplaySkills,
  type McpClientTemplate,
  type McpPermissionProfile,
} from "./mcp-config-builder.js";

interface ExtendedCapabilities extends Capabilities {
  desktop_credentials?: {
    has_paddle_token?: boolean;
    has_mineru_token?: boolean;
    has_translation_api_key?: boolean;
  };
  ai_service?: {
    configured?: boolean;
    has_llm_api_key?: boolean;
  };
}

interface SkillInstallNotice {
  tone: "status" | "success" | "warning" | "error";
  message: string;
  retryTarget?: McpSkillsInstallTarget;
}

const INSTALL_TARGET_LABELS: Record<McpSkillsInstallTarget, string> = {
  antigravity: "Antigravity",
  claude: "Claude Code",
  codex: "Codex",
};

async function copyTextToClipboard(text: string): Promise<void> {
  if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    await navigator.clipboard.writeText(text);
    return;
  }
  if (typeof document !== "undefined") {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    try {
      document.execCommand("copy");
    } finally {
      textarea.remove();
    }
    return;
  }
  throw new Error("当前环境不支持剪贴板写入。");
}

function credentialBadge(ready: boolean | undefined): { label: string; className: string } {
  if (ready === true) {
    return { label: "已配置", className: "runtime-asset-state is-ready" };
  }
  if (ready === false) {
    return { label: "未配置", className: "runtime-asset-state is-missing" };
  }
  return { label: "待检测", className: "runtime-asset-state" };
}

export function McpIntegrationPanel({ active = true }: { active?: boolean }) {
  const capabilitiesState = useCapabilities(active);
  const capabilities = capabilitiesState.capabilities as ExtendedCapabilities | null;
  const desktopAvailable = hasDesktopMcpBridge();

  const [desktopInfo, setDesktopInfo] = useState<McpIntegrationInfo | null>(null);
  const [infoLoading, setInfoLoading] = useState(false);
  const [infoError, setInfoError] = useState("");

  const [client, setClient] = useState<McpClientTemplate>("antigravity");
  const [profile, setProfile] = useState<McpPermissionProfile>("full");
  const [allowRawApi, setAllowRawApi] = useState(false);
  const [copyNotice, setCopyNotice] = useState<{ tone: "success" | "error"; message: string } | null>(null);

  const [skillBusyTarget, setSkillBusyTarget] = useState<string>("");
  const [skillNotice, setSkillNotice] = useState<SkillInstallNotice | null>(null);

  const loadDesktopInfo = useCallback(async () => {
    if (!hasDesktopMcpBridge()) {
      setDesktopInfo(null);
      setInfoError("");
      return;
    }
    setInfoLoading(true);
    try {
      const info = await getDesktopMcpIntegrationInfo();
      setDesktopInfo(info);
      setInfoError("");
    } catch (error: any) {
      setInfoError(error?.message || "无法读取桌面 MCP 集成信息。");
    } finally {
      setInfoLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!active) {
      return;
    }
    void loadDesktopInfo();
  }, [active, loadDesktopInfo]);

  const resolvedApiBase = desktopInfo?.apiBase || apiBase();

  const builtConfig = useMemo(
    () =>
      buildMcpClientConfig({
        client,
        profile,
        allowRawApi,
        desktopInfo,
        apiBaseFallback: resolvedApiBase,
      }),
    [client, profile, allowRawApi, desktopInfo, resolvedApiBase],
  );

  const displaySkills = useMemo(() => resolveDisplaySkills(desktopInfo), [desktopInfo]);

  const mcpServerStatus = useMemo(() => {
    if (desktopInfo?.nodeServerReady) {
      return {
        label: "已就绪",
        className: "runtime-asset-state is-ready",
        detail: desktopInfo.isPackaged
          ? "桌面打包零依赖模式，无需额外安装 Python 或 Node。"
          : "开发模式（已构建单文件 MCP 服务，可零依赖启动）。",
      };
    }
    if (desktopInfo && desktopInfo.pythonServerPath) {
      return {
        label: "开发源码模式",
        className: "runtime-asset-state is-ready",
        detail: "当前未检测到单文件构建产物，已自动提供 Python 源码入口配置。",
      };
    }
    if (desktopAvailable) {
      return {
        label: infoLoading ? "检测中" : "待就绪",
        className: "runtime-asset-state is-missing",
        detail: infoLoading
          ? "正在探测本地 MCP 服务与 Skills 目录…"
          : "未找到内置 MCP 服务入口，已切换为 Python 启动命令模板。",
      };
    }
    return {
      label: "浏览器模式",
      className: "runtime-asset-state is-missing",
      detail: "当前在浏览器中打开，推荐在桌面客户端使用零依赖接入或参考下方 Python 配置。",
    };
  }, [desktopAvailable, desktopInfo, infoLoading]);

  const credentialItems = useMemo(() => {
    const creds = capabilities?.desktop_credentials;
    const aiService = capabilities?.ai_service;
    return [
      { id: "paddle", label: "PaddleOCR", ready: creds?.has_paddle_token },
      { id: "mineru", label: "MinerU", ready: creds?.has_mineru_token },
      { id: "translation", label: "翻译模型", ready: creds?.has_translation_api_key },
      {
        id: "ai",
        label: "AI 问答",
        ready:
          typeof aiService?.has_llm_api_key === "boolean"
            ? aiService.has_llm_api_key
            : aiService?.configured,
      },
    ];
  }, [capabilities]);

  function handleRefresh() {
    setCopyNotice(null);
    capabilitiesState.refresh();
    void loadDesktopInfo();
  }

  async function handleCopyConfig() {
    try {
      await copyTextToClipboard(builtConfig.content);
      setCopyNotice({ tone: "success", message: "配置已复制到剪贴板。" });
    } catch (error: any) {
      setCopyNotice({ tone: "error", message: error?.message || "复制失败，请手动选中上方内容复制。" });
    }
  }

  async function handleInstallSkills(target: McpSkillsInstallTarget, force = false) {
    setSkillBusyTarget(target);
    setSkillNotice(null);
    try {
      const result = await installDesktopMcpSkills(target, { force });
      const targetName = INSTALL_TARGET_LABELS[target];
      if (result.installed.length > 0 && result.skipped.length === 0) {
        setSkillNotice({
          tone: "success",
          message: `已将 ${result.installed.length} 套技能安装到 ${targetName}（${result.targetDir}）。`,
        });
      } else if (result.installed.length > 0 && result.skipped.length > 0) {
        setSkillNotice({
          tone: "status",
          message: `已安装 ${result.installed.length} 套，跳过已存在的 ${result.skipped.length} 套（${result.targetDir}）。`,
          retryTarget: target,
        });
      } else {
        setSkillNotice({
          tone: "status",
          message: `${targetName} 目录已存在全部 ${result.skipped.length} 套技能（${result.targetDir}），未覆盖。`,
          retryTarget: target,
        });
      }
    } catch (error: any) {
      setSkillNotice({
        tone: "error",
        message: error?.message || "安装 Skills 失败，请检查目标目录权限。",
      });
    } finally {
      setSkillBusyTarget("");
    }
  }

  async function handleOpenSkillsDir() {
    setSkillBusyTarget("open");
    setSkillNotice(null);
    try {
      const result = await openDesktopSkillsDirectory();
      setSkillNotice({
        tone: "success",
        message: `已打开 Skills 目录：${result.skillsDir}`,
      });
    } catch (error: any) {
      setSkillNotice({
        tone: "error",
        message: error?.message || "无法打开 Skills 目录。",
      });
    } finally {
      setSkillBusyTarget("");
    }
  }

  async function handleCopySkillsPath() {
    const targetPath = desktopInfo?.skillsDir || "";
    if (!targetPath) {
      setSkillNotice({ tone: "warning", message: "当前未解析到本地 Skills 路径。" });
      return;
    }
    try {
      await copyTextToClipboard(targetPath);
      setSkillNotice({ tone: "success", message: `已复制 Skills 路径：${targetPath}` });
    } catch (error: any) {
      setSkillNotice({ tone: "error", message: error?.message || "复制路径失败。" });
    }
  }

  return (
    <div className="capability-options-form" data-mcp-integration-panel="">
      <SettingSection
        title="连接与凭证状态"
        description="核对本地服务地址、内置 MCP 启动模式以及可供外部 Agent 自动复用的脱敏凭证状态。"
        actions={
          <button
            type="button"
            className="app-button secondary runtime-refresh"
            disabled={infoLoading}
            onClick={handleRefresh}
          >
            刷新状态
          </button>
        }
      >
        <div className="mcp-status-grid">
          <article className="runtime-asset-item">
            <header className="runtime-asset-head">
              <h5>本地服务地址</h5>
              <span className="runtime-asset-state is-ready">
                {desktopAvailable ? "桌面连接" : "Web 模式"}
              </span>
            </header>
            <p className="mcp-mono-value">{resolvedApiBase}</p>
            <p>外部 Agent 启动时将自动探测本地动态端口，无需手动维护端口号。</p>
          </article>

          <article className="runtime-asset-item">
            <header className="runtime-asset-head">
              <h5>内置 MCP 服务</h5>
              <span className={mcpServerStatus.className}>{mcpServerStatus.label}</span>
            </header>
            <p>{mcpServerStatus.detail}</p>
          </article>
        </div>

        <div className="mcp-credential-block">
          <div className="mcp-credential-grid" aria-label="脱敏凭证就绪状态">
            {credentialItems.map((item) => {
              const badge = credentialBadge(item.ready);
              return (
                <div key={item.id} className="mcp-credential-chip">
                  <span className="mcp-credential-name">{item.label}</span>
                  <span className={badge.className}>{badge.label}</span>
                </div>
              );
            })}
          </div>
          <p className="credential-dialog-note">
            外部 Agent 将通过安全凭证引用自动复用，无需重复填写密钥。
          </p>
        </div>

        {infoError ? <SettingAlert tone="error">{infoError}</SettingAlert> : null}
      </SettingSection>

      <SettingSection
        title="一键复制外部 Agent 配置"
        description="选择客户端模板与权限档位，复制配置后重启外部 Agent 即可直接调用 RetainPDF。"
        badge={builtConfig.mode === "bundled_node" ? "零依赖模式" : "Python 模式"}
      >
        <div className="mcp-config-controls">
          <SelectField
            label="客户端模板"
            value={client}
            choices={MCP_CLIENT_CHOICES}
            onChange={(next) => {
              setClient(next as McpClientTemplate);
              setCopyNotice(null);
            }}
          />
          <SelectField
            label="权限档位"
            value={profile}
            choices={MCP_PROFILE_CHOICES}
            onChange={(next) => {
              const nextProfile = next as McpPermissionProfile;
              setProfile(nextProfile);
              if (nextProfile !== "full") {
                setAllowRawApi(false);
              }
              setCopyNotice(null);
            }}
          />
        </div>

        <ToggleField
          label="允许受控原始接口访问"
          description="仅全权限模式可用，默认关闭。开启后将向外部 Agent 额外开放受控原始接口工具。"
          value={profile === "full" && allowRawApi}
          disabled={profile !== "full"}
          onChange={(checked) => {
            setAllowRawApi(checked);
            setCopyNotice(null);
          }}
        />

        {builtConfig.mode === "python" ? (
          <p className="credential-dialog-note">
            当前未检测到内置单文件 MCP 服务，已自动切换为 Python 启动命令（请确保本机已安装所需 Python 依赖）。
          </p>
        ) : null}

        <div className="mcp-config-preview" data-mcp-config-preview="">
          <pre>
            <code>{builtConfig.content}</code>
          </pre>
        </div>

        <p className="credential-dialog-note">{builtConfig.hint}</p>

        <div className="capability-actions-bar">
          <button type="button" className="app-button" onClick={() => void handleCopyConfig()}>
            一键复制配置
          </button>
        </div>

        {copyNotice ? (
          <SettingAlert tone={copyNotice.tone}>{copyNotice.message}</SettingAlert>
        ) : null}
      </SettingSection>

      <SettingSection
        title="外部 Agent Skills 套件"
        description="内置 4 套场景化技能指引，帮助外部 Agent 遵循最佳实践完成翻译、重渲染、检索问答与术语表运维。"
        badge={desktopInfo?.skillsReady ? "4 套已内置" : "4 套标准套件"}
      >
        <div className="runtime-assets-grid">
          {displaySkills.map((skill) => (
            <article key={skill.id} className="runtime-asset-item">
              <header className="runtime-asset-head">
                <h5>{skill.title}</h5>
                <span className="runtime-asset-state is-ready">{skill.id}</span>
              </header>
              <p>{skill.summary}</p>
            </article>
          ))}
        </div>

        {desktopAvailable ? (
          <div className="capability-actions-bar mcp-skills-actions">
            <button
              type="button"
              className="app-button secondary"
              disabled={Boolean(skillBusyTarget) || !desktopInfo?.skillsReady}
              onClick={() => void handleInstallSkills("antigravity")}
            >
              {skillBusyTarget === "antigravity" ? "安装中…" : "安装到 Antigravity"}
            </button>
            <button
              type="button"
              className="app-button secondary"
              disabled={Boolean(skillBusyTarget) || !desktopInfo?.skillsReady}
              onClick={() => void handleInstallSkills("claude")}
            >
              {skillBusyTarget === "claude" ? "安装中…" : "安装到 Claude Code"}
            </button>
            <button
              type="button"
              className="app-button secondary"
              disabled={Boolean(skillBusyTarget) || !desktopInfo?.skillsReady}
              onClick={() => void handleInstallSkills("codex")}
            >
              {skillBusyTarget === "codex" ? "安装中…" : "安装到 Codex"}
            </button>
            <button
              type="button"
              className="app-button secondary"
              disabled={Boolean(skillBusyTarget) || !desktopInfo?.skillsReady}
              onClick={() => void handleOpenSkillsDir()}
            >
              打开 Skills 文件夹
            </button>
            <button
              type="button"
              className="app-button secondary"
              disabled={!desktopInfo?.skillsDir}
              onClick={() => void handleCopySkillsPath()}
            >
              复制 Skills 路径
            </button>
          </div>
        ) : (
          <p className="credential-dialog-note">
            请在 RetainPDF 桌面客户端中一键安装 Skills 套件或打开本地 Skills 文件夹。
          </p>
        )}

        {skillNotice ? (
          <SettingAlert
            tone={skillNotice.tone}
            action={
              skillNotice.retryTarget ? (
                <button
                  type="button"
                  className="app-button secondary setting-alert-action"
                  disabled={Boolean(skillBusyTarget)}
                  onClick={() => void handleInstallSkills(skillNotice.retryTarget!, true)}
                >
                  覆盖更新
                </button>
              ) : undefined
            }
          >
            {skillNotice.message}
          </SettingAlert>
        ) : null}
      </SettingSection>
    </div>
  );
}
