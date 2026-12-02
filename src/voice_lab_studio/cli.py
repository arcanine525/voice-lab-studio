"""CLI entry point for ``voice-lab-studio`` (serve, mcp)."""

from __future__ import annotations

import argparse
import os

from voice_lab_studio import __version__


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    if args.worker_url:
        os.environ["STUDIO_WORKER_URL"] = args.worker_url
    uvicorn.run(
        "voice_lab_studio.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from voice_lab_studio.mcp_server import main as mcp_main

    argv = ["--transport", args.transport, "--host", args.host, "--port", str(args.port)]
    if args.studio_url:
        argv += ["--studio-url", args.studio_url]
    if args.worker_url:
        argv += ["--worker-url", args.worker_url]
    if args.output_dir:
        argv += ["--output-dir", args.output_dir]
    return int(mcp_main(argv))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voice-lab-studio",
        description="Voice Lab Studio Control Plane & MCP Server",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Run the FastAPI Studio Backend server")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8080)
    p_serve.add_argument("--worker-url", default=None, help="Initial TTS worker URL override")
    p_serve.add_argument("--reload", action="store_true")
    p_serve.set_defaults(handler=cmd_serve)

    p_mcp = sub.add_parser("mcp", help="Run the Voice Lab MCP server (stdio or streamable-http)")
    p_mcp.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    p_mcp.add_argument("--host", default="0.0.0.0")
    p_mcp.add_argument("--port", type=int, default=8090)
    p_mcp.add_argument("--studio-url", default=None)
    p_mcp.add_argument("--worker-url", default=None)
    p_mcp.add_argument("--output-dir", default=None)
    p_mcp.set_defaults(handler=cmd_mcp)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))
