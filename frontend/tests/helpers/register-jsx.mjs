import { register } from "node:module";

if (typeof globalThis.navigator === "undefined") {
  Object.defineProperty(globalThis, "navigator", {
    value: { userAgent: "node" },
    configurable: true,
    writable: true,
  });
}

register(new URL("./jsx-loader.mjs", import.meta.url));
