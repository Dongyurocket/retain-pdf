// home 页 React 生产入口。
// 顺序保证：先 bootstrapDesktopRuntime() 拉取桌面动态端口（41200+）与持久化配置，
// 再建 composition、绑事件桥、执行 services.initialize() 与 createRoot().render。

import { bootstrapHomeEntry } from "./boot.js";

void bootstrapHomeEntry();
