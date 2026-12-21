# OCR Provider 列表

## 接口

```http
GET /api/v1/providers/ocr
```

用于发现后端当前支持的 OCR provider、凭据字段、可配置 options、能力和产物布局。

## 响应示例

```json
{
  "code": 0,
  "message": "ok",
  "data": [
    {
      "key": "paddle",
      "display_name": "PaddleOCR",
      "provider_kind": "remote",
      "credential": {
        "field": "paddle_token",
        "env": "RETAIN_PADDLE_API_TOKEN",
        "required_for": ["remote_url", "local_upload"]
      },
      "options": {
        "paddle_model": {
          "type": "string",
          "default": "PaddleOCR-VL-1.6",
          "aliases": {
            "paddleocr-vl": "PaddleOCR-VL-1.6"
          }
        }
      },
      "capabilities": {
        "supports_remote_url_submit": true,
        "supports_local_file_upload": true,
        "supports_polling": true,
        "supports_download_bundle": true,
        "supports_extra_formats": false,
        "supports_formula_toggle": false,
        "supports_table_toggle": false
      },
      "artifact_layout": {
        "provider_result_json": "paddle_result.json",
        "provider_bundle_zip": "paddle_bundle.zip",
        "provider_raw_dir": "paddle_raw",
        "layout_json": "paddle_result.json"
      }
    }
  ]
}
```

## provider_kind

- `remote`: 后端内置远程 provider，例如 MinerU、Paddle。
- `local_command`: 配置型本地命令 provider。
- `remote_command`: 配置型远程命令 provider。

## 生效限额、模型默认项与可选依赖

`GET /api/v1/providers/ocr` 描述 Provider 定义；运行时限制和依赖就绪状态另读 `GET /api/v1/capabilities`：

- `ocr.providers.{provider}` 包含 `max_bytes`、`max_pages`、`supports_auto_chunking`，取服务端当前配置；`0` 表示未配置限额。
- 默认 MinerU 为 200 MiB / 600 页，Paddle 为 100 MiB / 999 页。Paddle 支持符合条件的本地上传自动分片，整文件字节限制可豁免，页数限制保留；无统一 50 MB 拦截。
- 分片适用于 `book` / `translate` 本地上传，无选页、自定义 Paddle API URL，且 `options.transport` 不为 `official_cli`；其它请求由服务端按普通限额校验。
- Paddle 模型默认项：默认模型为 `PaddleOCR-VL-1.6`；选择 `PaddleOCR-VL-1.8` 时，跨页后处理三项（`restructure_pages`、`merge_tables`、`relevel_titles`）默认关闭（`false`），且支持 VL-1.8 专属参数（`use_layout_deform`、`layout_split_formula` 及变形阈值）；`PaddleOCR-VL-1.6` / `1.5` 跨页三项默认开启（`true`）。显式传入的参数始终优先保留。
- `ocr.scan_ocr_installed` 检查当前 Python ABI 下 `rapidocr` 与 `onnxruntime` 是否可用，异常诊断通过 `ocr.scan_ocr_reason` 返回（如 `python_abi_mismatch`）。桌面端开启 `RETAIN_PDF_OPTIONAL_ASSETS=on_demand` 时，可通过 `/api/v1/runtime-assets/download`（`{"asset_ids": ["scan_ocr"]}`）按需安装扫描件公式编号识别离线包。

完整响应见 [能力与运行资产](../../core/api/index.md#能力与运行资产)。

## 前端规则

- 不要硬编码 provider 参数表。
- 表单字段从 `credential` 和 `options` 生成。
- `credential` 为 `null` 时不展示凭据输入。
- provider-specific 非密钥参数写入 `ocr.options`。
