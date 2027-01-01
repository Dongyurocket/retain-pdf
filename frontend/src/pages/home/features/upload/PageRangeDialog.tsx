// 专业翻译对话框(React 版 <page-range-dialog>,对照 components/dialogs/page-range-dialog.js)。
//
// Dialog 渲染层(阶段 C 收官批,shadcn 改造):从原生 <dialog>+showModal/close
// 换成 radix-ui 的 Dialog 原语(DialogPrimitive.Root/Portal/Overlay/Content),
// 继续用现有 desktop-dialog/desktop-shell 视觉体系,不套默认皮肤。开合状态
// 仍然是 uploadView store 的 pageRangeDialogOpen 字段(铁律:不改 store,只换
// 渲染层),onOpenChange(false) 统一走 uploadViewActions.patch 回写。
//
// 顺手修的真实 bug(蓝图早就记录、commit d238471 也提过的已知遗留):背板点击
// 原来触发的是 uploadFeature.applyPageRanges()(相当于"确认应用"),Escape
// 走的却是另一条只清 pageRangeDialogOpen 标志、不应用的路径——同一个对话框
// 两种关闭方式语义不一致,且和其余 8 个对话框"背板/Esc/关闭按钮都是纯关闭"
// 的约定不符。这里统一成纯关闭语义:三种关闭方式(背板点击走 Radix 的
// onPointerDownOutside/outside-click 检测、Esc、关闭按钮 DialogPrimitive.Close)
// 都只 patch pageRangeDialogOpen:false,不触发任何应用副作用。
//
// 确认过不会导致功能缺失:读 upload/controller.js#applyPageRanges 可知它的
// 全部实现就是 viewPort.closePageRangeDialog()——这个对话框早已没有独立的
// "确认后才提交"的字段(页码区间在上传区域的输入框里直接读写,术语表选择也是
// <select onChange> 直接写 store,两者都是实时生效,不经这个对话框把关)。也
// 就是说 apply 和"纯关闭"在当前实现下本来就是同一件事,统一语义不丢失任何
// 用户可达的操作路径:对话框内"完成"按钮(#page-range-apply-btn)依然在,
// 效果和背板点击/Esc 完全一致。
//
// 术语表下拉由 workflow store 的 glossaries/selectedGlossaryId 驱动
// (镜像 workflow/view.js setDeveloperGlossaryOptions 的选项语义,含
// 「已删除或不可用」兜底项)。
//
// 触发按钮(HeroUpload.jsx 的 #page-range-btn)和本对话框跨子树,Radix 默认
// 的 triggerRef 焦点归还失效,复用 use-dialog-return-focus.js(同其余 8 个
// 对话框的先例)。

import { Dialog as DialogPrimitive } from "radix-ui";
import { useEffect, useState } from "react";
import { useStoreSnapshot } from "../../../../shared/react/use-store.js";
import { useHomeServices } from "../../home-services-context.js";
import { useDialogReturnFocus } from "../../../../shared/react/use-dialog-return-focus.js";
import { SelectField, SettingDisclosure, ToggleField } from "../settings/OptionFields.jsx";
import { useCapabilities } from "../settings/use-capabilities.js";

export function PageRangeDialog() {
  const services = useHomeServices();
  const upload = useStoreSnapshot(services.stores.uploadView);
  const workflow = useStoreSnapshot(services.stores.workflowView);

  const open = Boolean(upload.pageRangeDialogOpen);
  const { onCloseAutoFocus } = useDialogReturnFocus(open);
  const feature = services.features.workflowFeature;
  const [overrides, setOverrides] = useState<Record<string, any>>({});
  const { rprAvailable, rprStatus, rprReason } = useCapabilities(open);
  useEffect(() => { if (open) setOverrides(feature?.getTaskOverrides?.() || {}); }, [open, upload.uploadId]);
  function update(patch: Record<string, unknown>) {
    setOverrides((current) => ({ ...current, ...patch }));
    feature?.setTaskOverrides?.(patch);
  }

  // Esc / 背板点击 / 关闭按钮都经这一个回调回写 store,纯关闭,不触发应用副作用。
  function handleOpenChange(nextOpen) {
    if (!nextOpen) {
      services.uploadViewActions.patch({ pageRangeDialogOpen: false });
    }
  }

  const selectedId = `${overrides.glossaryId ?? feature?.developerConfigWithDefaults?.().glossaryId ?? ""}`.trim();
  const hasSelected = !selectedId
    || workflow.glossaries.some((glossary) => glossary.glossaryId === selectedId);

  return (
    <page-range-dialog data-hydrated="1">
      <DialogPrimitive.Root open={open} onOpenChange={handleOpenChange}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="desktop-dialog-overlay" />
          <DialogPrimitive.Content
            id="page-range-dialog"
            className="desktop-dialog page-range-dialog professional-translate-dialog"
            onCloseAutoFocus={onCloseAutoFocus}
          >
            <div className="desktop-shell">
              <div className="desktop-head">
                <DialogPrimitive.Title asChild>
                  <h2 id="page-range-title">单次任务选项</h2>
                </DialogPrimitive.Title>
                <DialogPrimitive.Close asChild>
                  <button id="page-range-close-btn" type="button" className="dialog-close-btn" aria-label="关闭">×</button>
                </DialogPrimitive.Close>
              </div>
              <div className="desktop-body">
                <p id="page-range-limit-text" className="muted">选择本次翻译使用的术语表。页码范围可直接在上传区域填写。</p>
                <label className="professional-glossary-field">
                  <span>术语表</span>
                  <select
                    id="job-glossary-id"
                    value={selectedId}
                    onChange={(event) => {
                      update({ glossaryId: event.target.value });
                    }}
                  >
                    <option value="">不使用术语表</option>
                    {workflow.glossaries.map((glossary) => (
                      <option key={glossary.glossaryId} value={glossary.glossaryId}>
                        {glossary.name}
                        {Number.isFinite(glossary.entryCount) ? ` (${glossary.entryCount})` : ""}
                      </option>
                    ))}
                    {!hasSelected ? (
                      <option value={selectedId}>{`已删除或不可用: ${selectedId}`}</option>
                    ) : null}
                  </select>
                </label>
                <SelectField label="本次翻译模式" value={overrides.translationMode || ""} choices={[["", "沿用全局设置"], ["sci", "学术科技"], ["fast", "快速通用"]]}
                  onChange={(translationMode) => update({ translationMode: translationMode || undefined })} />
                <SelectField label="本次排版引擎" value={overrides.renderConfig?.engine || ""} onChange={(engine) => update({ renderConfig: engine ? { engine } : {} })}>
                  <option value="">沿用全局设置</option><option value="typst">Typst</option>
                  <option value="rpr_fit" disabled={!rprAvailable}>
                    {rprStatus === "available"
                      ? "精准排版引擎"
                      : rprStatus === "loading"
                        ? "精准排版引擎（检测中…）"
                        : rprStatus === "error"
                          ? "精准排版引擎（探测失败）"
                          : "精准排版引擎（不可用）"}
                  </option>
                </SelectField>
                {rprStatus !== "available" ? <p className="credential-dialog-note" data-rpr-status={rprStatus}>{rprReason}</p> : null}
                {rprAvailable && overrides.renderConfig?.engine === "rpr_fit" ? <p className="credential-dialog-note">精准排版引擎仅支持思源宋体，且不支持双语对照与指定页码范围（选页将自动回退 Typst）。</p> : null}
                <SettingDisclosure title="高级任务选项">
                  <ToggleField label="仅翻译暂不渲染" value={overrides.workflow === "translate"} onChange={(translateOnly) => update({ workflow: translateOnly ? "translate" : undefined })} />
                </SettingDisclosure>
              </div>
                <div className="desktop-footer actions">
                  <button
                    id="page-range-clear-btn"
                    type="button"
                    className="app-button secondary"
                    onClick={() => {
                      // 仅停用本次术语表覆盖，绝不清空已选页码范围
                      update({ glossaryId: "" });
                      services.uploadViewActions.patch({ pageRangeDialogOpen: false });
                    }}
                  >
                    不使用
                  </button>
                  <button
                    id="page-range-apply-btn"
                    type="button"
                    className="app-button"
                    onClick={() => services.features.uploadFeature?.applyPageRanges()}
                  >
                    完成
                  </button>
                </div>
            </div>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </page-range-dialog>
  );
}
