> Status: Archived (历史迭代计划/验收记录) | Canonical: `doc/core/api/local-dev.md`

# RetainPDF `scan_ocr` 下载解压误报 `unsafe tar path`（根因分析与修复计划）

> **文档性质**：Bug 根因分析与可执行修复计划（当前未修改任何业务源码，可直接派发给 Codex 实施）。  
> **创建日期**：2026-12-10  
> **基线版本**：`main` @ `ab85a710a`  
> **影响范围**：`backend/rust_api/src/runtime_assets/download.rs`（Rust 侧 `.tgz` 安全解压器）及对应单元测试 `backend/rust_api/src/runtime_assets/tests.rs`。  
> **是否需要重打/重传 Release 包**：**不需要**。已发布的 `scan-ocr-runtime-v3.10.0-cp311-win32-x64.tgz` 是符合 POSIX PAX 规范的合法归档，修复 Rust 解压校验后即可直接通过现有 SHA-256 校验并安装成功。

---

## 1. 现象与影响

用户在界面点击安装可选引擎「扫描件公式编号识别（RapidOCR）」时，下载完成后解压阶段报错并回滚为「下载失败」：

```text
source https://github.com/Dongyurocket/retain-pdf/releases/download/scan-ocr-runtime-v3.10.0-cp311/scan-ocr-runtime-v3.10.0-cp311-win32-x64.tgz failed: unsafe tar path: site-packages/onnxruntime/tools/ort_format_model/ort_flatbuffers_py/fbs/DeprecatedKernelCreateInfos.py
```

随后常规设置区显示「扫描件公式编号增强：未启用（可选，不影响常规翻译）· 上次安装失败，可重试」，无论重试多少次都会在同一个文件处稳定失败。

---

## 2. 根因分析

这是一个 **Python `tarfile.PAX_FORMAT` 100 字节 USTAR 截断回退字段** 与 **Rust tar 解压器过度校验被覆盖的 `header_name`** 叠加触发的 Bug：

1. **打包侧生成了标准 PAX 扩展头 + 100 字节截断 USTAR 头**：
   - [build_scan_ocr_bundle.py](file:///c:/Users/yusen/Downloads/retain-pdf/backend/scripts/devtools/build_scan_ocr_bundle.py#L375-L390) 使用 `tarfile.open(..., format=tarfile.PAX_FORMAT)` 打包离线包。
   - `onnxruntime` 中包含一个完全合法的相对路径，长度恰好为 **102 字节**：
     ```text
     site-packages/onnxruntime/tools/ort_format_model/ort_flatbuffers_py/fbs/DeprecatedKernelCreateInfos.py
     ```
   - 因为 `102 > 100`（USTAR 头部 `header[0..100]` 的 `name` 字段上限为 100 字节），Python `tarfile.PAX_FORMAT` 按 POSIX.1-2001 规范写出两条记录：
     1. `type = 'x'`（PAX 扩展头）：携带完整路径 `path=site-packages/onnxruntime/tools/ort_format_model/ort_flatbuffers_py/fbs/DeprecatedKernelCreateInfos.py`；
     2. `type = '0'`（文件头）：将 100 字节的 USTAR `name` 兼容回退字段截断为前 100 字节——恰好切在 `.py` 的点号后面：
        ```text
        site-packages/onnxruntime/tools/ort_format_model/ort_flatbuffers_py/fbs/DeprecatedKernelCreateInfos.
        ```
2. **Rust 解压器在已有 PAX/GNU 长路径覆盖时，仍校验被丢弃的 `header_name`**：
   - [download.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/download.rs#L580-L586) 中：
     ```rust
     let name = next_path.take().unwrap_or_else(|| header_name.clone());
     let allow_trailing_slash = kind == b'5';
     if !safe_relative_path(&header_name, allow_trailing_slash)
         || !safe_relative_path(&name, allow_trailing_slash)
     {
         bail!("unsafe tar path: {name}");
     }
     ```
   - [manifest.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/manifest.rs#L255-L260) 的 `safe_relative_path` 为防范 Windows 尾部点/空格文件名问题，要求每个路径段 `!part.ends_with(['.', ' '])`。
   - 于是被截断成 `...DeprecatedKernelCreateInfos.`（以 `.` 结尾）的 `header_name` 触发 `safe_relative_path` 返回 `false`；即便真正用于落盘的 `name` 完全合法，解压器仍报错退出，并且报错文案打印的是 `{name}`，导致表面看起来像把合法 `.py` 路径误判为不安全路径。
3. **同类隐患**：
   - 任何路径超过 100 字节、且第 100 字节恰好落在 `.`、空格、` `/` `（普通文件不允许尾斜杠）或截断出 `/.`、`/..` 的 PAX（`b'x'`）或 GNU 长路径（`b'L'`）归档成员，都会触发完全相同的误拒。

---

## 3. 解决方案

### 3.1 修复 Rust tar 解压路径校验（核心改动）

修改 [download.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/download.rs#L540-L588)：

1. **仅校验最终生效路径 `name`，不再校验已被 `next_path` 覆盖丢弃的 `header_name`**：
   ```rust
   let name = next_path.take().unwrap_or(header_name);
   let allow_trailing_slash = kind == b'5';
   if !safe_relative_path(&name, allow_trailing_slash) {
       bail!("unsafe tar path: {name}");
   }
   ```
   - **安全性论证**：
     - 当存在 PAX `path=...`（`b'x'`）或 GNU 长路径（`b'L'`）时，`header_name` 已被彻底丢弃，不会传入 `visit()`，不会参与 `strip_prefix` 或 `staging.join(...)`，不会触碰文件系统。
     - 真正落盘的 `name` 会在 `for_each_tar_entry`（L582）与 `unpack_and_verify`（L441，剥离 `strip_prefix` 后）各做一次 `safe_relative_path` 校验，路径穿越、绝对路径、盘符、尾部点/空格、硬链接/软链接（`b'1'`/`b'2'`/`b'K'`/PAX `linkpath`）仍被严格拦截。
     - 当 PAX 扩展头不包含 `path`（例如只带 `mtime` 或 `size`）或普通 USTAR 成员没有扩展头时，`next_path` 为 `None`，`name` 回退为 `header_name`，因此 `header_name` 仍会被完整校验。
2. **顺手加固 PAX 扩展头覆盖逻辑（L541-L547）**：
   - 将无条件赋值 `next_path = overrides.path; next_size = overrides.size;` 改为按 `Some(...)` 更新：
     ```rust
     if let Some(path) = overrides.path {
         next_path = Some(path);
     }
     if let Some(size) = overrides.size {
         next_size = Some(size);
     }
     ```
     避免多个元数据头组合时不含 `path` 的 PAX 头意外清空已解析的长路径覆盖。

### 3.2 补齐 Rust 单元测试（回归 + 安全反向用例）

在 [tests.rs](file:///c:/Users/yusen/Downloads/retain-pdf/backend/rust_api/src/runtime_assets/tests.rs) 中新增覆盖以下场景的测试：

1. **精确复现用例（PAX 长路径截断为尾点）**：
   - 构造含 `b'x'` PAX 扩展头（`path=site-packages/onnxruntime/tools/ort_format_model/ort_flatbuffers_py/fbs/DeprecatedKernelCreateInfos.py`）且 USTAR 100 字节 `header[0..100]` 截断为 `...DeprecatedKernelCreateInfos.` 的 `.tgz`；
   - 断言 `unpack_and_verify` 成功解压并在 `staging` 中生成正确文件。
2. **其他 USTAR 截断边界用例**：
   - PAX `b'x'` 覆盖合法路径，而 USTAR 截断字段恰好以 `/` 结尾（普通文件 `b'0'`）或以空格结尾；
   - GNU 长路径 `b'L'` 覆盖合法路径，而 USTAR 截断字段以 `.` 结尾；
   - 均断言解压成功。
3. **安全反向用例（必须继续拒绝）**：
   - PAX `b'x'` 的 `path` 为 `../escape`、`/absolute`、`site-packages/bad.`（即使 USTAR `header_name` 写成合法的 `safe.txt`）→ 必须返回 `unsafe tar path`；
   - PAX `b'x'` 仅含 `size` / `mtime`（不含 `path`），而 USTAR `header_name` 为 `../escape` 或 `site-packages/bad.` → 必须返回 `unsafe tar path`；
   - GNU `b'L'` 的长路径为 `../escape`（即使 USTAR `header_name` 合法）→ 必须返回 `unsafe tar path`。

---

## 4. 改动文件清单

| 文件路径 | 改动类型 | 说明 |
| --- | --- | --- |
| `backend/rust_api/src/runtime_assets/download.rs` | 修改 | 仅对生效路径 `name` 执行 `safe_relative_path`；PAX `b'x'` 改为按 `Some` 更新 `next_path`/`next_size` |
| `backend/rust_api/src/runtime_assets/tests.rs` | 修改 | 新增 PAX / GNU `b'L'` 长路径截断正向测试与恶意路径反向安全测试 |

> 不改动 `backend/config/runtime_assets.json`，不改动 `build_scan_ocr_bundle.py`，不需要重新上传 GitHub Release。

---

## 5. 验证与验收标准

1. **Rust 单元测试（必须在 Windows PowerShell / VS Developer PowerShell 中执行，勿在 Git Bash 下运行 `cargo`）**：
   ```powershell
   cd backend/rust_api
   cargo test runtime_assets
   ```
   - 全部 `runtime_assets` 测试通过，包括新增的 PAX/GNU 长路径正向与安全反向用例。
2. **可选真包实机复验**：
   - 启动本地或桌面端 `retain-pdf`（使用重新编译后的 `rust_api` 二进制），在设置页点击「重试安装 scan_ocr」；
   - 预期下载 `scan-ocr-runtime-v3.10.0-cp311-win32-x64.tgz` 后 SHA-256 校验与解压全部通过，状态变为「已安装」，扫描件公式编号增强显示已就绪。

---

## 6. Codex 派发任务说明（可直接复制派发）

- **任务目标**：修复 `backend/rust_api/src/runtime_assets/download.rs` 在解压 PAX（`b'x'`）/ GNU 长路径（`b'L'`）tar 归档时，对已被覆盖丢弃的 100 字节截断 `header_name` 误做 `safe_relative_path` 校验导致 `scan-ocr-runtime-v3.10.0-cp311-win32-x64.tgz` 解压失败的 Bug。
- **允许修改的文件**：
  - `backend/rust_api/src/runtime_assets/download.rs`
  - `backend/rust_api/src/runtime_assets/tests.rs`
- **具体要求**：
  1. 按本计划第 3.1 节修改 `for_each_tar_entry`（仅校验最终生效的 `name`，并将 `b'x'` 分支改为 `if let Some(...)` 更新 `next_path`/`next_size`）。
  2. 按本计划第 3.2 节在 `tests.rs` 补齐精确复现用例（102 字符 `DeprecatedKernelCreateInfos.py` 截断为尾 `.`）、其他截断边界（尾 `/`、尾空格、GNU `b'L'`）以及 PAX/GNU 恶意路径安全反向用例。
  3. 严禁修改 `backend/config/runtime_assets.json` 或放宽 `safe_relative_path` 的安全规则。
- **验收命令**：在 PowerShell 中于 `backend/rust_api` 目录执行 `cargo test runtime_assets`，全部通过并汇报修改 diff 与测试输出。
