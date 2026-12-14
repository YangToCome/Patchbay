#!/usr/bin/env bash
# Patchbay — WSL one-shot verification.
#
# Run from a WSL terminal, from the repo root:
#   bash wsl/wsl-setup-and-test.sh
#
# Checks three things:
#   1) WSL networking mode (nat / mirrored) — whether WSL2 can reach a Windows host port
#   2) whether a usable node exists inside WSL
#   3) joining the Windows-side ACC store through /mnt/c and messaging a participant
#
# Everything machine-specific is derived at runtime; override with WIN_USER=... if needed.
set -u

WIN_USER="${WIN_USER:-$(cmd.exe /c "echo %USERNAME%" 2>/dev/null | tr -d '\r')}"
if [ -z "${WIN_USER:-}" ]; then
  echo "could not determine the Windows username; re-run with: WIN_USER=<name> bash wsl/wsl-setup-and-test.sh"
  exit 1
fi
WIN_HOME="/mnt/c/Users/$WIN_USER"
REPO_WSL="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "windows user: $WIN_USER"
echo "repo (wsl):   $REPO_WSL"

echo
echo "== 1. WSL networking mode =="
wslinfo --networking-mode 2>/dev/null || grep -m1 nameserver /etc/resolv.conf || true
echo "(mirrored = shares localhost with the host; nat = host ports need the NAT gateway)"

echo
echo "== 2. node availability =="
if command -v node >/dev/null 2>&1; then
  WSL_NODE="$(command -v node)"
  echo "wsl node: $($WSL_NODE --version)"
else
  echo "no node inside WSL — trying a Windows node.exe through interop"
  WSL_NODE="$(ls -1t "$WIN_HOME"/.workbuddy/binaries/node/versions/*/node.exe 2>/dev/null | head -1)"
  if [ -z "${WSL_NODE:-}" ] || [ ! -x "$WSL_NODE" ]; then
    echo "no Windows node.exe found either. Either install node in WSL (sudo apt-get install -y nodejs npm)"
    echo "or point at one explicitly: WSL_NODE=/mnt/c/path/to/node.exe bash wsl/wsl-setup-and-test.sh"
    exit 1
  fi
  echo "using Windows node interop: $WSL_NODE"
fi

# acc-mcp is shipped by agents-can-communicate. Probe the npm global root
# (WSL first, then Windows npm through interop), then fall back to .workbuddy.
find_acc_mcp() {
  local root
  if command -v npm >/dev/null 2>&1; then
    root="$(npm root -g 2>/dev/null || true)"
    if [ -n "$root" ] && [ -f "$root/agents-can-communicate/bin/acc-mcp.mjs" ]; then
      printf '%s\n' "$root/agents-can-communicate/bin/acc-mcp.mjs"
      return 0
    fi
  fi
  if command -v cmd.exe >/dev/null 2>&1; then
    root="$(cmd.exe /c npm root -g 2>/dev/null | tr -d '\r')"
    if [ -n "$root" ]; then
      root="$(wslpath -u "$root" 2>/dev/null || true)"
      if [ -n "$root" ] && [ -f "$root/agents-can-communicate/bin/acc-mcp.mjs" ]; then
        printf '%s\n' "$root/agents-can-communicate/bin/acc-mcp.mjs"
        return 0
      fi
    fi
  fi
  ls -1t "$WIN_HOME"/.workbuddy/binaries/node/versions/*/node_modules/agents-can-communicate/bin/acc-mcp.mjs 2>/dev/null | head -1
}
ACC_MCP_JS="${ACC_MCP_JS:-$(find_acc_mcp)}"
if [ -z "${ACC_MCP_JS:-}" ]; then
  echo "acc-mcp.mjs not found. Install agents-can-communicate, or set ACC_MCP_JS=<path to acc-mcp.mjs>"
  exit 1
fi

echo
echo "== 3. join the bridge workspace via /mnt/c and send a message =="
export ACC_DATA_HOME="${ACC_DATA_HOME:-$WIN_HOME/AppData/Local}"
export ACC_MCP_WORKSPACE="${ACC_MCP_WORKSPACE:-$WIN_HOME/.acc-bridge}"
export ACC_MCP_PARTICIPANT="${ACC_MCP_PARTICIPANT:-wsl-test}"
PROBE_JS="$REPO_WSL/wsl/acc-wsl-probe.mjs"
NODE_WIN=0
case "$WSL_NODE" in
  *.exe|*.EXE) NODE_WIN=1 ;;
esac
if [ "$NODE_WIN" = "1" ]; then
  # Windows node.exe interop cannot resolve /mnt/c or WSL absolute paths.
  ACC_DATA_HOME="$(wslpath -w "$ACC_DATA_HOME")"
  ACC_MCP_WORKSPACE="$(wslpath -w "$ACC_MCP_WORKSPACE")"
  ACC_MCP_JS="$(wslpath -w "$ACC_MCP_JS")"
  PROBE_JS="$(wslpath -w "$PROBE_JS")"
fi
export ACC_DATA_HOME ACC_MCP_WORKSPACE ACC_MCP_JS PROBE_JS WSL_NODE REPO_WSL
"$WSL_NODE" "$PROBE_JS"

echo
echo "== 4. verify on the Windows side =="
echo "In any harness session already attached to the same workspace:"
echo "  acc inbox --session <sid> --generation <gen>"
echo "expected: fromParticipantId=$ACC_MCP_PARTICIPANT subject=hello-from-wsl"
