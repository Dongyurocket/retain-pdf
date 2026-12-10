# rpr 排版引擎（render.engine = "rpr_fit"）

`engine/` 是 [retain-pdf-rendering](https://github.com/wxyhgk/retain-pdf-rendering)（MIT）运行时文件的**复制品**，
固定在 `UPSTREAM` 记录的提交上。不用 npm git 依赖或子模块：Docker 镜像和桌面包构建时不能依赖联网拉 GitHub。

| 文件 | 作用 |
| --- | --- |
| `engine/` | 引擎源码最小集合（`bin/rpr-retain.js`、`bin/rpr-fit.js`、`bin/rpr-table.js`（表格排版：表格译文按原表的框重排，渲染的 `render/output/tables` 用）、`bin/rpr-math-check.js`（公式检查服务，backend/math 的 retainpdf_math 用它判断译文公式能不能渲染）、`src/`、`data/fonts`（宽度表与后备字体；思源宋体用本仓库 `resources/fonts` 那份，`sync.sh` 不复制）、`package.json`、`LICENSE`）与 `COMMIT` |
| `package.json` / `package-lock.json` | 运行时 npm 依赖：`mathjax-full`（锁 3.2.1，公式）与 `fontkit`（锁 2.0.4，引擎直接写 PDF 时嵌入、整形字体） |
| `UPSTREAM` | 来源仓库、ref、提交号、同步时间 |
| `sync.sh` | 从引擎仓库指定提交重新复制 `engine/` |

**不要直接改 `engine/` 里的文件**：改引擎仓库，再 `./sync.sh <提交>` 同步过来。

## 开发环境

需要 Node ≥ 22.8。引擎自己写 PDF，不需要 Typst（只有设 `RETAIN_RPR_ENGINE_OUTPUT=typst` 对照时才用 Typst 0.15.1）。

```sh
cd backend/rendering-engine
npm ci --omit=dev --ignore-scripts   # 装 mathjax-full、fontkit 到 ./node_modules（已被 gitignore）
```

没装的话引擎路线会回退 Typst（`pipeline_summary.render_engine.fallback_reason = engine_dependencies_missing`），任务不失败。

同步新版本引擎：

```sh
backend/rendering-engine/sync.sh                      # 默认 ~/Code/retain-pdf-rendering 的 main
backend/rendering-engine/sync.sh <ref> <引擎仓库路径>
```

## Python 侧怎么找它

见 `backend/pipeline/retainpdf_pipeline/render/output/rpr/engine_cli.py`：

- 引擎目录：`RETAIN_RPR_ENGINE_DIR`，未设置时用仓库里的本目录；
- Node：`RETAINPDF_NODE_BIN`（桌面端指向 Electron 本体，配 `ELECTRON_RUN_AS_NODE=1`）→ PATH 里的 `node`；
- 字体：目录与 Typst 路线相同（`RETAIN_PDF_TYPST_FONT_DIRS` 等，含 `resources/fonts` 的思源宋体），用 `--font-path` 传给引擎；引擎再找自带的 `data/fonts/fallback`（Typst 内置的那几个后备字体，授权见其 NOTICE）。
- 输出：默认 `--output pdf`（引擎直接写 PDF）；`RETAIN_RPR_ENGINE_OUTPUT=typst` 改用引擎的 Typst 输出（需要 `TYPST_BIN` → PATH），只用于对照。

Docker 构建与下述运行时归档都会删掉 `mathjax-full` 中不用的 `es5/`、`ts/`、`components/`。
桌面端 `desktop/scripts/prepare-app.mjs` 不内置本目录；引擎通过可选资产按需安装。

## 按需分发归档

分发源采用 `Dongyurocket/retain-pdf` GitHub Releases 静态 `.tgz` 资产。先在 `desktop/` 安装依赖，再从仓库根执行：

```sh
node backend/rendering-engine/scripts/pack-runtime.mjs
node backend/rendering-engine/scripts/pack-runtime.mjs <输出目录>
```

默认输出为忽略跟踪的 `data/rpr-fit-runtime-dist/rpr-fit-runtime-<引擎版本>-<COMMIT前12位>.tgz`，旁边保存同名 `.json` 元数据。脚本在临时目录执行 `npm ci --omit=dev --ignore-scripts`，裁剪声明、source map、文档/测试及 bin 链接，保留许可证、NOTICE、字体与运行时代码。同一源码、lockfile 和 Node/zlib 版本下，文件排序、权限、UID/GID、时间戳固定，归档可逐字节复现。

归档根直接是 `engine/`、`node_modules/` 和根 package 文件，**`strip_prefix` 为 `""`**；`required_entries` 均相对此根。脚本逐项解析 USTAR header，检查 checksum、路径穿越、必需文件，并显式断言软/硬链接均为 0；解压到干净目录后用 Electron（`ELECTRON_RUN_AS_NODE=1`、Node ≥22.8）验证 CLI 输入错误契约、MathJax 公式 SVG 和 fontkit 后备字体整形。JSON 给出 SHA-256、归档字节数、解压文件总字节数及 `max_unpacked_bytes` 建议上限（总量的 125% + 16 MiB，向上取整至 MiB）。脚本只生成本地产物，不发布 Release，也不修改资产清单。

## CLI 契约

```
node engine/bin/rpr-fit.js --input in.json --out-dir DIR [--output pdf|typst] [--typst BIN] [--font-path DIR]...
```

输入 `rpr_fit_input_v1`、输出 `DIR/overlay.pdf` + `DIR/report.json`（`rpr_fit_report_v1`）。`bin/rpr-retain.js`
（`rpr_retain_input_v1`，retain-pdf 定字号）还在引擎包里，retain-pdf 2026-11-02 起不再调用。
细节见引擎仓库 README 的「retain-pdf 接入（CLI）」一节。退出码 0 成功；2 输入错误；1 其他，stderr 一行 `{"error": "..."}`。

## 调试：layout.json

引擎直接写 PDF 时，在输出目录（rpr_fit：`rendered/typst/rpr-fit-engine/out/`，rpr：`rendered/typst/rpr-engine/out/`）
里同时写 `layout.json`（schema `rpr_layout_v1`）：PDF 只从它画出。逐行记录整行文字、基线、每个字簇的
横坐标与文字、每个公式的 LaTeX 与盒子，坐标单位 pt、原点在页面左上角、y 朝下（与 OCR 框同一坐标系）。
看、比对或手改它之后重画：

```bash
node engine/bin/rpr-layout-pdf.js --layout <out>/layout.json --out /tmp/overlay.pdf --font-path resources/fonts
```

没改过的文件重画出逐字节相同的 PDF。重画的是叠加层；要看成品，把它叠回底图（rpr_fit 的
`rpr-fit-base.pdf`）即可。

