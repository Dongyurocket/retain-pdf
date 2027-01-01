/** Serialize restarts and stop only processes owned by this desktop instance. */
function createBackendRestarter({
  isExternal,
  getChildren,
  setStopping,
  stop,
  start,
  checkCanRestart = null,
}) {
  let pending = null;
  return function restart() {
    if (pending) return pending;
    pending = (async () => {
      if (isExternal()) throw new Error("当前复用外部后端，请在该服务所属进程中重启。");
      if (typeof checkCanRestart === "function") {
        await checkCanRestart();
      }
      setStopping(true);
      try {
        const results = await Promise.allSettled(getChildren().filter(Boolean).map((child) => stop(child)));
        const failure = results.find((result) => result.status === "rejected");
        if (failure) throw failure.reason;
      } finally {
        setStopping(false);
      }
      const startResult = await start();
      return startResult && typeof startResult === "object"
        ? { ok: true, ...startResult }
        : { ok: true };
    })().finally(() => { pending = null; });
    return pending;
  };
}

function stopOwnedChild(child, killTree, timeoutMs = 10000) {
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      child.removeListener("exit", done);
      reject(new Error("本地服务停止超时，请关闭桌面端后重试。"));
    }, timeoutMs);
    function done() { clearTimeout(timer); resolve(); }
    child.once("exit", done);
    try { killTree(child.pid); }
    catch (error) { clearTimeout(timer); child.removeListener("exit", done); reject(error); }
  });
}

module.exports = { createBackendRestarter, stopOwnedChild };
