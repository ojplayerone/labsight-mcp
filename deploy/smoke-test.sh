#!/usr/bin/env bash
# Smoke test from the Docker host: checks auth, lists tools and calls lab_overview.
# Usage (in the labsight-mcp folder):  ./deploy/smoke-test.sh [tool_name]
set -euo pipefail
cd "$(dirname "$0")/.."

MCP_HOST=$(grep -E '^MCP_HOST=' .env | cut -d= -f2-)
MCP_TOKEN=$(grep -E '^MCP_TOKEN=' .env | cut -d= -f2-)
TOOL=${1:-lab_overview}
URL="https://${MCP_HOST}:8444/mcp"

[ -f labsight-mcp-root.crt ] || docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./labsight-mcp-root.crt >/dev/null
CURL=(curl -sS --cacert labsight-mcp-root.crt -H "Accept: application/json, text/event-stream"
      -H "Content-Type: application/json" -H "MCP-Protocol-Version: 2025-06-18")
INIT='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke-test","version":"1"}}}'

pretty() { python3 -m json.tool 2>/dev/null || cat; }

echo "1. Without a token (expect 401):"
"${CURL[@]}" -o /dev/null -w '   HTTP %{http_code}\n' -d "$INIT" "$URL"

echo "2. With the token (expect the server name):"
"${CURL[@]}" -H "Authorization: Bearer ${MCP_TOKEN}" -d "$INIT" "$URL" | pretty | grep -E '"name"|"version"' | head -2

echo "3. Tools:"
"${CURL[@]}" -H "Authorization: Bearer ${MCP_TOKEN}" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' "$URL" | pretty | grep -E '^ +"name"' | sed 's/^ */   /'

echo "4. ${TOOL}:"
"${CURL[@]}" -H "Authorization: Bearer ${MCP_TOKEN}" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"${TOOL}\",\"arguments\":{}}}" "$URL" \
  | python3 -c 'import json,sys; r=json.load(sys.stdin); print(json.dumps(r.get("result",{}).get("structuredContent") or r, indent=2))'
