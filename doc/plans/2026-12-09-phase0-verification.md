> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/frontend/README.md`

# Phase 0 修复与验收记录

日期：2026-12-09。范围：`2026-12-09-frontend-capability-completion-plan.md` 第 3 节与第 6 节 Phase 0 的 13 项修复；未新增 Phase 1–3 设置面板。未执行 commit 或 push。

## 逐项改动

以下路径均相对仓库根目录。

| 编号 | 修改文件 | 核心改动与回归覆盖 |
| --- | --- | --- |
| 1 / F-P0-1 | `frontend/src/js/features/workflow/{rules,developer-dialog,controller,payload}.ts` | 归一化保留并校验九项翻译参数；兼容 `translationOptions` 与 `renderConfig` / `renderOptions`，生成完整请求。回归覆盖零值、非法值、旧弹窗保存、上传与书架实际 POST。 |
| 2 / F-P0-2 | `frontend/src/js/config/{storage,persisted-config,desktop-persistence}.ts`；`frontend/src/js/features/credentials/{browser,persistence,dialog-values}.ts`；`frontend/src/pages/home/composition/create-credentials.ts`；`desktop/src/main/desktop-config.js` | 对齐 model / baseUrl / url / translationOptions / renderConfig；等待任务选项持久化后刷新 UI；部分 IPC 响应保留保存快照。回归使用真实桌面配置文件与 IPC 适配器，并用受控 Promise 检查保存顺序。 |
| 3 / F-P0-3 | `frontend/src/js/config/model-constants.ts`；`frontend/src/js/features/workflow/rules.ts`；`backend/scripts/services/translation/llm/shared/control_context.py` | context 使用 needed / all / off，glossary 使用 matched / all / off，补 precise；前端与 Python 均迁移 none → off、full → all。 |
| 4 / F-P0-4 | `frontend/src/js/features/workflow/{rules,controller,payload,developer-dialog}.ts`；`frontend/src/js/features/credentials/dialog-values.ts` | workers=0 保持自动并发；请求超时默认 120 秒，进程墙默认 1800 秒；兼容旧 timeoutSeconds。回归检查默认值、显式值与零并发。 |
| 5 / F-P1-1 | `frontend/src/js/api/documents.ts`；`frontend/src/js/features/app-actions/submit-flow.ts`；`frontend/src/js/features/workflow/controller.ts`；`frontend/src/pages/home/composition/{create-library-domain,external,types}.ts`；`frontend/src/pages/home/features/library/{domain/controller,types}.ts`；`frontend/src/pages/home/features/library/detail/{BookDetailDialog.tsx,use-book-detail-translate.ts,panels/BookTranslateLaunchForm.tsx,panels/BookTranslationWorkflowPanel.tsx}` | 书架复用完整 ocr / translation / render / runtime 请求；submitJson 幂等键；409 活跃派生任务切转；补术语表选择和统一凭据、余额预检。回归覆盖请求头、请求体、409、预检阻断和选择器选项。 |
| 6 / F-P1-2 | `desktop/src/main/backend-env.js` | 移除废弃 RUST_API_NORMAL_MAX_BYTES / RUST_API_NORMAL_MAX_PAGES 注入；桌面测试检查环境对象。动态上传限额 UI 留在后续阶段。 |
| 7 / F-P1-3 | `frontend/src/pages/home/features/glossaries/{GlossaryEditor,GlossaryImportPanel}.tsx` | 表头与 context / note 输入列对齐；TXT 模板首行换行。回归检查渲染后的列值及模板行列数。 |
| 8 / F-P1-4 | `frontend/src/pages/home/features/workflow/workflow-config.ts`；`frontend/src/pages/home/composition/external.ts`；`frontend/src/js/config/providers.ts`；`desktop/src/main/desktop-config.js`；`frontend/src/js/reader/ai/{config,ask-answerer}.ts`；`frontend/src/js/api/ai.ts`；`frontend/src/pages/home/features/home-ask/use-home-ask-runtime.ts`；`backend/ai_service/retainpdf_ai/{config,app,agent}.py` | 补字体统一默认值导出；OCR provider 接受合法标识符并回退 paddle；AI 消费完整 URL，按请求经 llm_url 透传。测试实际 HTTP URL 与请求级配置隔离。 |
| 9 / B-P0-1 | `backend/rust_api/src/models/input/render.rs` | 清理去字策略重复项并加入 typst_fill；测试集合无重复且包含该策略。 |
| 10 / B-P0-2 | `backend/rust_api/src/services/jobs/facade/command/stage_retry.rs`；`backend/rust_api/src/api_tests/jobs_retry/retry_stage.rs` | 原地渲染覆写后验证 render / OCR / runtime；失败恢复旧 PDF 并返回 400。路由测试覆盖路径穿越、非法去字策略、命令选项与零超时，并检查原 PDF 和数据库终态。 |
| 11 / B-P0-3 | `backend/rust_api/src/ocr_provider/mineru/client.rs`；`backend/rust_api/src/job_runner/ocr_flow/mineru_retry.rs`；`backend/rust_api/src/services/provider_probe.rs`；`backend/scripts/services/mineru/{mineru_api,submission,job_flow}.py` | 本地 v4 上传补公式、表格、语言、格式数组、is_ocr 与页码范围；同步上传调用方和探针。Rust / Python 均检查完整负载及布尔反转。 |
| 12 / B-P1-1 | `backend/rust_api/src/worker_command/{stage_specs.rs}`；`backend/rust_api/src/worker_command.rs`；`backend/rust_api/src/services/job_validation.rs`；`backend/scripts/entrypoints/domain_prewarm.py`；`backend/scripts/services/translation/llm/domain_context.py` | domain prewarm 传递并消费完整 URL；book / translate / render 统一检查进程超时大于零。测试 stage spec URL、预热配置作用域恢复及各工作流正负超时。 |
| 13 / B-P1-2 | `backend/scripts/services/ocr_provider/provider_pipeline.py`；`backend/scripts/services/translation/entrypoints/{from_ocr_pipeline,translate_only_pipeline}.py`；`backend/scripts/services/translation/llm/shared/stage_options.py`；`backend/scripts/services/translation/public/__init__.py`；`backend/translation-agent/retainpdf_translation_agent_engine/agent_flow.py` | OCR 后整书流水线建立 LLM 配置作用域；过滤编排选项后传递 provider 扩展；同步上下文、术语表与记忆模式。Agent review 支持布尔、字符串和旧 split_review；11 例专项测试。 |

## 主要测试文件

- `frontend/tests/phase0-config-contract.test.mjs`：Web / 桌面往返、归一化、术语表、书架请求、幂等与冲突、异步落盘、部分 IPC 响应。
- `frontend/tests/{workflow-payload,ocr-providers-config,credentials-validation}.test.mjs`：参数默认值与合法 provider 标识符。
- `desktop/src/main/desktop-config.test.mjs`：真实磁盘、runtime / browser 响应及废弃环境变量。
- Rust 新增断言位于上述 render、MinerU client、job_validation、worker_command 与 retry_stage 测试模块。
- `backend/python-tests/translation/test_phase0_contracts.py`：MinerU 负载与调用、枚举迁移、prewarm 和两个实际流水线入口的配置作用域。
- `backend/translation-agent/tests/test_engine_review_options.py`：11 例 review 兼容性。
- `backend/ai_service/tests/{test_agent,test_tools_and_app}.py`：完整 URL 请求与请求级覆写。

## 本轮验收中修复的存量阻塞

全量运行暴露的存量失败一并处理：

- `backend/scripts/services/ocr_provider/local_command_driver.py`：Windows 使用 CreateProcess 的原生参数解析，避免 POSIX shlex 删除路径反斜线；`test_local_command_ocr_driver.py` 新增含空格路径用例。
- `backend/scripts/services/translation/services/memory/job_memory.py`：锁键只解析父目录，避免 Windows 解析目标文件时短暂持有句柄，与并发原子替换冲突；既有 24 次并发写测试通过。
- `backend/python-tests/conftest.py`、`backend/scripts/devtools/tests/conftest.py`：隔离 stage 入口改动的布局全局变量和 OCR 配置缓存，消除测试顺序依赖。
- `test_provider_pipeline_entry.py`：为已模拟翻译执行的测试提供显式假凭据。
- `test_typst_pikepdf_source_cleanup.py`：按既有 sampled 背景覆盖行为校正旧断言。
- `test_body_font_inheritance.py`：检查短行继承字号后禁用二次缩放的既有契约。
- `test_provider_runtime_contract.py`：默认模型断言与仓内 frontend / Python 的 deepseek-flash 保持一致。
- `test_retrying_translator_fallbacks.py`：分块成功测试返回长度合理的模拟译文，继续经过真实截断校验。

## 命令实测结果

Windows PowerShell；Python 使用符合项目 `<3.12` 约束的隔离环境：
`C:/Users/yusen/AppData/Local/Temp/retainpdf-phase0-venv/Scripts/python.exe`，版本 3.11.16。
运行前将该环境的 Scripts 加到 PATH，并设置 `PYTHONUTF8=1`；未使用全局 Python 3.12 作为最终验收环境。

| 命令 | 最终结果 | 日志（仓库根，未纳入版本控制） |
| --- | --- | --- |
| `npm --prefix frontend run typecheck` | 通过 | `frontend-typecheck-phase0.log` |
| `npm --prefix frontend run build` | 通过 | `frontend-build-phase0.log` |
| `npm --prefix frontend test` | 799 passed，0 failed | `frontend-test-phase0.log` |
| `npm --prefix desktop test` | 29 passed，0 failed | `desktop-test-phase0.log` |
| `npm --prefix desktop run verify-frontend-sync` | 通过；内部执行 build、prepare-app --frontend-only、两项 smoke | `desktop-sync-phase0.log` |
| `cargo test`，目录 `backend/rust_api` | 410 passed，0 failed；main / doc tests 均通过 | `rust-test-phase0.log` |
| `python backend/rust_api/scripts/check_architecture.py` | 通过，0 违例 | 终端输出 |
| `python backend/python-tests/run_python_tests.py` | 1396 passed，3 skipped，0 failed | `python-test-phase0.log` |
| `python backend/scripts/devtools/check_pipeline_architecture.py` | 通过，0 违例 | 终端输出 |
| `python -m pytest backend/translation-agent/tests/test_engine_review_options.py -q` | 11 passed | `translation-agent-phase0.log` |
| `python -m pytest backend/translation-agent/tests/test_engine_review_options.py backend/ai_service/tests -q` | 46 passed | `agent-ai-test-phase0.log` |
| 清理后 `node desktop/scripts/prepare-app.mjs --frontend-only` + `npm --prefix desktop run smoke:frontend-desktop` | 通过 | `desktop-smoke-final-phase0.log` |
| `git diff --check` | 通过 | 终端输出 |

Python 三项 skip 原因：缺少可选样本 PDF；缺少可选 Brotli 字体子集依赖；Windows 无 SIGALRM interval timer。PyMuPDF SWIG 和 FastAPI 测试客户端有依赖弃用告警，未产生失败。

## 额外视觉检查：存量问题

额外运行 `npm --prefix frontend run visual:check`，未通过：

- home 与截图基线差异 33034 像素（2.55%）。
- detail 与截图基线差异 21083 像素（1.63%）。
- reader 阶段等待 `#reader-boot-loading.hidden` 超时。

将未修改的 HEAD 前端用 `git archive` 导出到独立临时目录，在同一 Python / Playwright 环境运行原始脚本，复现了相同像素计数及相同选择器超时。未更新视觉基线，未将其计为通过。对照日志为 `frontend-visual-phase0.log` 与 `frontend-visual-baseline-phase0.log`。

## 工作区清理

- `frontend/vendor/` 内容与 HEAD 无实质差异，已还原同步造成的换行噪声；同样还原无内容变化的 CSS 与 detail bundle。
- 保留有实质修改的 app / reader bundle、HTML 缓存标识与生成版本文件。
- 两个未跟踪 egg-info 目录已移出工作区，归档至 `C:/Users/yusen/AppData/Local/Temp/retainpdf-phase0-build-metadata/`；不纳入交付。
- 清理后重新复制前端到桌面目录并执行 smoke，确保最终目录同步。
- 原始计划文件保持未跟踪状态，未覆盖或提交。全部修复保留在当前 worktree。
