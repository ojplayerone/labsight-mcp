"""Run labsight-mcp.

  labsight-mcp            streamable HTTP on MCP_LISTEN (default 0.0.0.0:8765), path /mcp, bearer token
  labsight-mcp --stdio    stdio, for a local client that starts the server itself

Environment:
  LABSIGHT_URL          e.g. http://dashboard:8000 (Labsight container on the same Docker network)
  LABSIGHT_API_TOKEN    same value as DASH_API_TOKEN in Labsight's .env
  MCP_TOKEN             bearer token clients must send (HTTP mode only, 32+ characters)
  MCP_ALLOWED_HOSTS     comma-separated Host header values to accept (HTTP mode)
  MCP_LISTEN            host:port to listen on (HTTP mode)
  MCP_STATS_TOKEN       optional: token Labsight uses for GET /stats (audit counts); unset = /stats off
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import sys

from . import __version__
from .audit import Audit
from .client import LabsightClient
from .server import build_server


def main() -> None:
    parser = argparse.ArgumentParser(prog="labsight-mcp", description="Read-only MCP server for Labsight")
    parser.add_argument("--stdio", action="store_true", help="use stdio instead of HTTP")
    parser.add_argument("--new-token", action="store_true", help="print a random token and exit")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()

    if args.new_token:
        print(secrets.token_urlsafe(32))
        return

    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr
    )  # stdout belongs to the MCP protocol in stdio mode
    try:
        client = LabsightClient(os.environ.get("LABSIGHT_URL", ""), os.environ.get("LABSIGHT_API_TOKEN", ""))
    except ValueError as exc:
        sys.exit(f"labsight-mcp: {exc}")
    audit = Audit()
    server = build_server(client, audit)

    if args.stdio:
        server.run("stdio")
        return

    import uvicorn

    from .http import build_app

    hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
    try:
        app = build_app(
            server, os.environ.get("MCP_TOKEN", ""), hosts, audit, os.environ.get("MCP_STATS_TOKEN", "").strip()
        )
    except ValueError as exc:
        sys.exit(f"labsight-mcp: {exc}")
    host, _, port = os.environ.get("MCP_LISTEN", "0.0.0.0:8765").rpartition(":")
    uvicorn.run(
        app,
        host=host or "0.0.0.0",
        port=int(port),
        server_header=False,
        access_log=False,
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
