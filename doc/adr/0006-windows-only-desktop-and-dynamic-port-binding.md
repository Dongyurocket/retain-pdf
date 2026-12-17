> Status: Accepted

# 0006 桌面端仅发布 Windows 并采用动态 bind 探测端口

## 背景

一方面，桌面端需要随包分发 Rust API、嵌入式 Python runtime、Typst 二进制与本地清理工具；同时维护 Windows / macOS / Linux 三端桌面签名与运行时构建会带来极高维护成本，而团队实际服务端场景已由 Linux Docker 覆盖。另一方面，Windows 上 Hyper-V、WSL2 与 Docker Desktop 的 HNS 会在开机时成块保留动态端口范围：固定绑定 `41000` / `42000` / `41100` 时常报 `10048` 失败，且 `netstat` 查不到占用、仅做 TCP `connect` 探测会误判为空闲。

## 决策

1. **单平台桌面交付**：Electron 桌面端（`desktop/`）只面向 Windows 10/11 x64 开发与发布 NSIS 安装包；Docker（`docker/delivery/`）只面向 Linux 服务器 Web 自建，不发布官方镜像，也不代表跨平台桌面支持。
2. **启动期真实 bind 探测 + 端口清单文件**：桌面端在启动主 API、multipart 与 AI 三个子服务前，按候选序列执行真实 `bind` 探测选取可用端口（支持环境变量显式固定），并将实际端口写入 `userData/runtime-ports.json`（退出时删除）；MCP 桥与外部消费者必须读取该文件并验证 `/health`，不再硬编码端口。

## 后果

- 发布流水线与测试只围绕 Windows NSIS 闭环，不新增 macOS / Linux 客户端构建目标。
- 外部集成（如 `mcp/retainpdf_mcp.py`）和排障脚本不能假设 API 永远监听 `41000`。
- 桌面端退出时必须同步清理整棵子进程树（Rust API、Python worker、AI 服务），避免残留进程占用旧端口与文件句柄。

## 被拒替代方案

- **固定硬编码端口并让用户手动修改系统端口保留区**：每次 Windows 更新或启用 WSL2 后都会复发，排查成本极高。
- **把 `connect()` 无响应当作端口空闲**：无法识别 HNS 保留端口，仍会在真正启动服务时崩溃。
