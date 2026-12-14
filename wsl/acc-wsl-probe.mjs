// ACC MCP probe for WSL: joins the Windows-side bridge workspace via /mnt/c
// and sends a message to participant "workbuddy", then waits for a reply.
//
// Run from WSL (see wsl-setup-and-test.sh). Requires node >= 20 in WSL.
// Key env (set by the wrapper script):
//   ACC_DATA_HOME=/mnt/c/Users/<win-user>/AppData/Local  <- share Windows store
//   ACC_MCP_PARTICIPANT=wsl-test
//   ACC_MCP_WORKSPACE=/mnt/c/Users/<win-user>/.acc-bridge
//   ACC_MCP_JS=<abs path to agents-can-communicate/bin/acc-mcp.mjs>
const NODE = process.env.WSL_NODE || "node";
const MCP = process.env.ACC_MCP_JS;
if (!MCP) {
  console.error("ACC_MCP_JS is not set — point it at .../agents-can-communicate/bin/acc-mcp.mjs");
  process.exit(1);
}

import { spawn } from "node:child_process";

const child = spawn(NODE, [MCP], {
  env: process.env, stdio: ["pipe", "pipe", "pipe"],
});
child.stdout.setEncoding("utf8");
child.stderr.setEncoding("utf8");
let buf = "";
let idc = 0;
const pending = new Map();
const RPC_TIMEOUT_MS = Number(process.env.ACC_RPC_TIMEOUT_MS || 110000);

function failPending(err) {
  for (const entry of pending.values()) entry.reject(err);
  pending.clear();
}

function rpc(method, params, timeoutMs = RPC_TIMEOUT_MS) {
  return new Promise((resolve, reject) => {
    const id = ++idc;
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`RPC timeout after ${timeoutMs}ms: ${method}`));
    }, timeoutMs);
    pending.set(id, {
      resolve: value => { clearTimeout(timer); resolve(value); },
      reject: err => { clearTimeout(timer); reject(err); },
    });
    try {
      child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
    } catch (err) {
      pending.delete(id);
      clearTimeout(timer);
      reject(err);
    }
  });
}

// Never hang on a crashed/silent child: fail every in-flight request.
child.on("error", err => failPending(err));
child.on("exit", (code, signal) => {
  failPending(new Error(`acc-mcp child exited (code=${code}, signal=${signal})`));
});

child.stdout.on("data", d => {
  buf += d;
  let idx;
  while ((idx = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, idx); buf = buf.slice(idx + 1);
    if (!line.trim()) continue;
    try {
      const j = JSON.parse(line);
      if (j.id && pending.has(j.id)) { pending.get(j.id).resolve(j); pending.delete(j.id); }
    } catch { /* partial line */ }
  }
});
child.stderr.on("data", d => process.stderr.write("[mcp-err] " + d));

const tool = async (name, args) => {
  const r = await rpc("tools/call", { name, arguments: args });
  if (r.error) throw new Error(JSON.stringify(r.error));
  const c = r.result?.content?.map(x => x.text || "").join("\n") || JSON.stringify(r.result);
  return c;
};

try {
  const init = await rpc("initialize", { protocolVersion: "2025-06-18",
    capabilities: {}, clientInfo: { name: "wsl-probe", version: "0.1" } });
  console.log("[probe] protocol:", init.result?.protocolVersion || init.result?.serverInfo?.version);
  child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");

  console.log("[probe] acc_status:", await tool("acc_status", {}));
  const sent = await tool("acc_message", { to: ["workbuddy"], subject: "hello-from-wsl",
    body: "wsl-bridge-hello" });
  console.log("[probe] acc_message:", sent.slice(0, 300));

  console.log("[probe] waiting up to 90s for a reply from workbuddy ...");
  const inbox = await tool("acc_inbox", { wait_seconds: 90 });
  console.log("[probe] acc_inbox:", inbox.slice(0, 600));
  console.log("[probe] DONE");
} catch (e) {
  console.error("[probe] FAILED:", e.message);
  process.exitCode = 1;
} finally {
  child.kill();
}
