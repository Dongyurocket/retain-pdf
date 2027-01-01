import { loadBrowserStoredConfig } from "../../config/persisted-config.js";
import {
  buildBrowserCredentialConfig,
  buildTaskOptionsFromDialogValues,
} from "./dialog-values.js";
import { createCredentialSetupModePort } from "./setup-mode-port.js";

export async function persistBrowserCredentialsFromDialog({
  applyHiddenCredentialInputs,
  applyCredentialInputs = applyHiddenCredentialInputs,
  currentOcrProvider,
  defaultModelApiKey,
  defaultModelBaseUrl,
  readHiddenCredentialInputs: _readHiddenCredentialInputs,
  readCredentialInputs: _readCredentialInputs,
  saveTaskOptions,
  saveBrowserStoredConfig,
  values,
}: any) {
  // 直接持久化表单结果，仅在持久化成功后更新当前运行态，避免失败时留脏运行态。
  const next = { ...loadBrowserStoredConfig(), ...buildBrowserCredentialConfig({
    values,
    currentOcrProvider,
    defaultModelApiKey,
  }) };
  await saveBrowserStoredConfig?.(next);
  await saveTaskOptions?.(buildTaskOptionsFromDialogValues({
    values,
    defaultModelBaseUrl,
  }));
  applyCredentialInputs(next);
  return next;
}

export async function persistDesktopCredentialsFromDialog({
  currentOcrProvider,
  defaultModelApiKey,
  defaultModelBaseUrl,
  saveTaskOptions,
  saveDesktopConfig,
  checkApiConnectivity,
  values,
  setupModePort = createCredentialSetupModePort(),
}: any) {
  const provider = currentOcrProvider();
  const paddleToken = values.paddleToken;
  const mineruToken = values.mineruToken;
  const ocrOptions = values.ocrOptions;
  // 与浏览器一致：只存用户在设置里填的 Key，不从 runtime 静默回填
  void defaultModelApiKey;
  const modelApiKey = `${values.modelApiKey || ""}`.trim();
  const taskOptions = buildTaskOptionsFromDialogValues({
    values,
    defaultModelBaseUrl,
  });
  const result = await saveDesktopConfig?.(
    {
      ocrProvider: provider,
      paddleToken,
      mineruToken,
      ocrOptions,
      modelApiKey,
      model: values.modelName,
      baseUrl: values.modelBaseUrl,
      url: values.modelUrl,
      translationOptions: buildBrowserCredentialConfig({ values, currentOcrProvider }).translationOptions,
      developerConfig: taskOptions,
      markConfigured: setupModePort.currentSetupMode(),
    },
    async () => {
      await checkApiConnectivity?.();
    },
  );
  // 若 saveDesktopConfig 已将 developerConfig 合并进单次原子 IPC，不再触发第二次串行写入。
  if (!result?.taskOptionsSaved) {
    await saveTaskOptions?.(taskOptions);
  }
  return result || {};
}
