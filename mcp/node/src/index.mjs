#!/usr/bin/env node
/**
 * RetainPDF Zero-Dependency Single-File Node MCP Server entrypoint.
 * Compatible with Node 20+ and Electron ELECTRON_RUN_AS_NODE=1.
 */

import { runStdio } from "./server.mjs";

runStdio(process.argv.slice(2));
