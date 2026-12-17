> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/api/local-dev.md`

# RetainPDF 扫描件公式编号识别（`ocr_crop` / `scan_ocr`）按需下载安装计划方案

> **文档性质**：功能设计与分阶段实施计划（仅生成计划文档，当前未修改该功能相关源码，待确认后派单实施）。  
> **创建日期**：2026-12-10  
> **基线版本**：`main` @ `906c212c4`（`v5.0.3`）+ 本地已合入 PDF 预览关闭修复  
> **已确认路线**：**方案 1 — 接入 `runtime-assets` 预打包离线包**（复用 `rpr_fit` 的 `optional: true` + `verify_mode: "archive_tree"` + SHA-256 校验 + 按需下载框架）。  
> **核心目标**：在不增大 Windows 桌面端基础安装包体积的前提下，让用户在「OCR 设置」和「运行与存储」界面一键下载、校验并启用本地扫描件公式编号识别（`rapidocr==3.10.0` + `onnxruntime`），零 `pip` 依赖、开箱即用。

---

## 1. 现状审计与架构复用点

基于当前仓库源码核查，现有基础设施已覆盖 80% 所需能力：

| 层次 | 现有实现 | 复用方式 |
| --- | --- | --- |
| **资产清单与下载器** | [runtime_assets.json](file:///c:/Users/yusen/Downloads/retain-pdf/backend/config/runtime_assets.json)、[manifest.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/manifest.rs)、[mod.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/mod.rs) | 已有 `optional: true`（受 `RETAIN_PDF_OPTIONAL_ASSETS=on_demand` 控制）、`ArchiveTree`（`.tgz` 解压 + `archive_sha256` + `max_unpacked_bytes` + `required_entries`）与 `platforms` 分平台结构（`typst` 已用） |
| **Python 侧只读资产读取** | [runtime_assets.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/foundation/config/runtime_assets.py) | 已有 `cached_asset_dir(name)`，从 `<data_root>/runtime-assets/current.json` 安全解析资产目录并防路径逃逸 |
| **能力探测与 OCR 消费** | [runtime_capabilities.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/runtime_capabilities.py)、[formula_number_ocr.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/formula_number_ocr.py)、[context.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/toc-agent/retainpdf_toc_agent_engine/context.py#L203) | 探测 `scan_ocr_installed`；消费端固定校验 `rapidocr==3.10.0` 内置的 `PP-OCRv6_det_small.onnx` / `PP-OCRv6_rec_small.onnx` SHA-256，防运行时私自联网下载权重 |
| **桌面端 Python 版本** | [.github/workflows/release-desktop.yml](file:///c:/Users/yusen/Downloads/retain-pdf/.github/workflows/release-desktop.yml#L52) | 桌面端发布环境固定为 **Python 3.11（`cp311`）+ Windows x64（`win32-x64`）** |
| **前端下载交互** | [RenderOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RenderOptionsPanel.tsx#L86-L135)、[RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx#L79-L111)、[OcrProviderPanels.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx#L118-L125) | `RuntimeOptionsPanel` 自动渲染全部资产卡片（加入 `scan_ocr` 后 2 列网格正好补齐为对称 `2×2`）；`OcrProviderPanels` 复刻 `RenderOptionsPanel` 的 `rpr_fit` 一键安装行与进度条 |

---

## 2. 技术方案设计

### 2.1 离线包规范与构建脚本（`scan_ocr` Bundle）

由于 `onnxruntime` 包含原生动态库（Windows `.pyd`/`.dll`、Linux `.so`），与操作系统及 Python 主次版本（ABI）强绑定，因此按 **平台 + Python ABI** 打包，采用与 `rpr_fit` 一致的 `.tgz` 归档格式：

- **包目录结构**：
  ```text
  BUNDLE_META.json
  site-packages/
    rapidocr/
      __init__.py
      models/
        PP-OCRv6_det_small.onnx
        PP-OCRv6_rec_small.onnx
      ...
    onnxruntime/
      __init__.py
      ...
    <rapidocr/onnxruntime 必需的小型纯 Python 依赖，如 pyclipper/shapely/pyyaml/coloredlogs/flatbuffers/sympy/mpmath/protobuf 等>
  ```
- **`BUNDLE_META.json` 契约**：
  ```json
  {
    "schema": "scan_ocr.bundle.v1",
    "platform": "win32-x64",
    "python_abi": "cp311",
    "rapidocr_version": "3.10.0",
    "onnxruntime_version": "<实际锁定版本>",
    "models": {
      "det": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
      "rec": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"
    }
  }
  ```
- **可复现构建脚本**：新增 `backend/scripts/devtools/build_scan_ocr_bundle.py`：
  1. 使用 `pip install --only-binary=:all: --python-version 3.11 --platform win_amd64 --implementation cp --abi cp311 --target <staging>/site-packages rapidocr==3.10.0 onnxruntime==<pinned>`（支持 `--platform linux-x64` 供服务器部署）。
  2. 清理 `__pycache__`、测试目录与冗余文档以压缩体积，同时**强制校验** `PP-OCRv6_det_small.onnx` 与 `PP-OCRv6_rec_small.onnx` 的 SHA-256 与 [formula_number_ocr.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/formula_number_ocr.py#L39-L42) 一致。
  3. 排除宿主 Python 环境已内置的基础包（如 `numpy`、`Pillow`、`opencv-python-headless` / 仅保留 `rapidocr` 与 `onnxruntime` 运行所需且不与宿主冲突的依赖，避免双份二进制冲突；最终以打包后在干净桌面端 Python 3.11 环境实测 `import rapidocr, onnxruntime` 为准）。
  4. 生成 `.tgz` 并打印 `archive_sha256`、`archive_size`、`unpacked_bytes`，可直接回填至 `backend/config/runtime_assets.json` 并上传至 GitHub Release（参考 `rpr-fit-runtime-v0.1.0-...` 标签约定，如 `scan-ocr-runtime-v3.10.0-cp311`）。

### 2.2 Rust `runtime_assets` 扩展（分平台可选 ArchiveTree）

- **`backend/config/runtime_assets.json`**：
  - 在 `assets` 下新增 `scan_ocr` 条目，结构结合 `typst`（`platforms`）与 `rpr_fit`（`optional: true` + `verify_mode: "archive_tree"`）：
    - `title`: `"扫描件公式编号识别（RapidOCR）"`
    - `version`: `"3.10.0-cp311"`
    - `optional`: `true`
    - `verify_mode`: `"archive_tree"`
    - `url_env`: `"RETAIN_PDF_SCAN_OCR_ARCHIVE_URL"`（支持自定义镜像/内网直链覆盖）
    - `platforms`:
      - `win32-x64`: `urls`、`archive_sha256`、`archive_size`、`max_unpacked_bytes`、`required_entries`
      - `linux-x64`: 可选同步提供或先留空（未配置的平台不在 `assets_for_this_machine()` 暴露或标为不可下载）
    - `required_entries`:
      - `BUNDLE_META.json`
      - `site-packages/rapidocr/__init__.py`
      - `site-packages/rapidocr/models/PP-OCRv6_det_small.onnx`
      - `site-packages/rapidocr/models/PP-OCRv6_rec_small.onnx`
      - `site-packages/onnxruntime/__init__.py`
- **`backend/rust_api/src/runtime_assets/manifest.rs`**：
  - 在 `ManifestAssets` 中新增 `scan_ocr: Option<PlatformArchiveSpec>`（或复用 `TypstSpec` 泛型为 `PlatformAssetSpec`），按当前目标平台（`win32-x64` / `linux-x64`）解析出 `AssetSpec { id: "scan_ocr", ... }`。
  - 若某平台尚未发布对应包（`urls` 为空或 `archive_sha256` 为空），不阻塞其他资产，`downloadable` 置为 `false`。
- **`backend/rust_api/src/runtime_assets/store.rs`**：
  - 无需额外特判，`installed_dir` 复用现有 `ArchiveTree` 校验（核对 `required_entries` 存在且在缓存目录内）。
- **Rust 启动 Python 进程环境**：
  - `capabilities.rs` 已传入 `RETAIN_PDF_RUNTIME_ASSETS_DIR`；确认任务执行器（`job_runner`）已透传 `RUST_API_DATA_ROOT` 或同步传入 `RETAIN_PDF_RUNTIME_ASSETS_DIR`，确保 `runtime_assets.py` 在探测与真实任务中解析到同一目录。

### 2.3 Python 按需挂载与 ABI 保护

- **`backend/scripts/foundation/config/runtime_assets.py`**：
  - 新增 `cached_scan_ocr_site_packages() -> tuple[Path | None, str]` 与 `ensure_scan_ocr_on_sys_path() -> tuple[Path | None, str]`：
    1. 通过 `cached_asset_dir("scan_ocr")` 查找已校验的资产目录；
    2. 读取 `BUNDLE_META.json`，校验 `python_abi`（如 `cp311`）是否匹配当前进程 `f"cp{sys.version_info.major}{sys.version_info.minor}"`；若不匹配，返回 `(None, "python_abi_mismatch")` 且**不注入 `sys.path`**（避免加载错版本 `.pyd` 触发崩溃）；
    3. 校验 `site-packages` 目录在缓存根内，将其追加至 `sys.path`（若尚未存在，避免覆盖宿主核心库）。
- **接入 3 处消费点**：
  1. [runtime_capabilities.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/rendering/output/runtime_capabilities.py)：在 `find_spec("onnxruntime") / find_spec("rapidocr")` 前调用 `ensure_scan_ocr_on_sys_path()`；除保留现有布尔字段 `scan_ocr_installed` 外，补充只读诊断字段 `scan_ocr_reason`（如 `python_abi_mismatch` 时提示用户当前 Python 版本与离线包不匹配）。
  2. [formula_number_ocr.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/services/document_schema/formula_number_ocr.py)：`RapidOcrEngine.__init__` 在 `import rapidocr` 前调用 `ensure_scan_ocr_on_sys_path()`；仍保持原有 ONNX SHA-256 严格校验。
  3. [context.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/toc-agent/retainpdf_toc_agent_engine/context.py#L203)：`_rapidocr_scan_line_detector()` 在导入 `rapidocr` 前安全尝试调用 `ensure_scan_ocr_on_sys_path()`（若独立运行无 `foundation` 模块则忽略），让扫描目录检测同步受益。

### 2.4 前端设置界面集成（对齐 `rpr_fit` 一键安装体验）

- **「运行与存储」Tab（[RuntimeOptionsPanel.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/settings/RuntimeOptionsPanel.tsx)）**：
  - 资产卡片列表自动渲染 `scan_ocr`，展示名称、版本、状态、下载进度、错误提示与「安装 / 重试安装」按钮（同时 4 项资产在 2 列网格中刚好形成对称 `2×2` 布局）。
- **「API 设置 → OCR 卡片」（[OcrProviderPanels.tsx](file:///c:/Users/yusen/Downloads/retain-pdf/frontend/src/pages/home/features/credentials/OcrProviderPanels.tsx)）**：
  - 复用 `useRuntimeAssets`（参考 `RenderOptionsPanel.tsx` 的 `rpr_fit` 安装区）：
    - 当 `scanReady === false` 且 `scanOcrAsset?.downloadable === true` 且 `state` 为 `missing` / `failed` 时，在「扫描件公式编号识别」选项旁显示紧凑安装条（`快速安装` / `重试安装` 按钮，调用 `runtime.install(["scan_ocr"])`）。
    - 下载中展示 `<progress>` 进度条与百分比；若有其他资产正在下载则禁用按钮并提示排队。
    - 安装完成（`state` 变为 `ready` / `bundled`）后自动刷新 `fetchCapabilities()`，更新 `scanReady = true`，显示成功提示「扫描件公式编号识别已就绪，可开启使用」。
    - 若服务端未开启按需下载（`downloadable === false`）或存在 `python_abi_mismatch`，展示直白说明，不展示无效按钮。

---

## 3. 分阶段实施路线

| 阶段 | 内容 | 交付物 |
| --- | --- | --- |
| **Phase 1：打包工具与 Release 资产准备** | 编写 `build_scan_ocr_bundle.py`，在本机生成 `win32-x64` + `cp311` 离线 `.tgz`，校验模型哈希并在 Python 3.11 隔离环境实测 `RapidOcrEngine` 可正常导入与推理；由用户/发版流程将 `.tgz` 上传至 GitHub Release | `build_scan_ocr_bundle.py`、实测校验记录、Release 资产 URL 与 SHA-256 |
| **Phase 2：Rust `runtime_assets` + Python 加载链路** | 扩展 `runtime_assets.json`、`manifest.rs`、`runtime_assets.py`、`runtime_capabilities.py`、`formula_number_ocr.py`、`toc-agent/context.py`，补齐 Rust 与 Python 单元测试 | 后端代码改动 + 离线单测全绿 |
| **Phase 3：前端一键安装 UI 与回归测试** | 在 `OcrProviderPanels.tsx` 接入 `scan_ocr` 一键安装与自动刷新（复用 `rpr_fit` 样式与 `useRuntimeAssets`），补充前端单测，重新构建前端并同步桌面端产物 | 前端代码/样式改动 + 单测 + `dist/` 同步 |

---

## 4. 验证与验收标准

1. **Rust 测试**：`cargo test`（PowerShell）中 `runtime_assets` 新增用例全部通过（涵盖分平台 `scan_ocr` 清单解析、`ArchiveTree` 校验、损坏归档拒绝、`current.json` 写入）。
2. **Python 测试**：`python backend/python-tests/run_python_tests.py` 通过，重点验证：
   - 缓存中存在合法 `scan_ocr`（`cp311`）时，`probe_capabilities()["scan_ocr_installed"] == True` 且 `RapidOcrEngine` 能完成加载；
   - `python_abi` 不匹配时安全降级为 `False` 且给出 `scan_ocr_reason`，不抛出未捕获异常；
   - 无缓存时保持原有零副作用跳过行为。
3. **前端验证**：`npm run typecheck`、`npm run build`、`npm test` 全绿；`desktop` 侧 `check-frontend-bundle.mjs` 通过。
4. **桌面端实机验收**：在 Windows 桌面端点击「OCR 设置」或「运行与存储」中的「快速安装扫描件公式编号识别」，下载校验完成后，无需重启即可看到状态切为「已就绪」，对扫描件 PDF 跑一次测试任务并在 `document.v1.json` 中确认出现 `source: "ocr_crop"` 记录。

---

## 5. 实施前需确认的 1 个前置项

- **离线包托管位置**：沿用 `rpr_fit` 现有模式，将构建好的 `scan-ocr-runtime-v3.10.0-cp311-win32-x64.tgz` 上传到个人仓库 `Dongyurocket/retain-pdf` 的 GitHub Release（例如 tag `scan-ocr-runtime-v3.10.0-cp311`），并在 `runtime_assets.json` 中填写正式 URL 与 SHA-256（同时支持 `RETAIN_PDF_SCAN_OCR_ARCHIVE_URL` 环境变量覆盖以便国内镜像/本地调试）。
