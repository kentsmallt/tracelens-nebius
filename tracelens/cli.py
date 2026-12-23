"""Command-line interface for TraceLens (Nebius Token Factory + NVIDIA Nemotron 3.5 Super VL)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from . import DEFAULT_MODEL, NEBIUS_CHAT_ENDPOINT, __version__
from .analyzer import analyze_logs
from .nebius_client import NebiusTokenFactoryClient, build_nebius_payload, encode_image_data_uri
from .redactor import redact_text
from .server import create_server


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tracelens",
        description="TraceLens: Multimodal Visual Incident Debugger powered by Nebius Token Factory (NVIDIA Nemotron 3.5 Super VL).",
    )
    parser.add_argument("--version", action="version", version=f"tracelens {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_red = sub.add_parser("redact", help="Scrub secrets and PII from an incident log file locally.")
    p_red.add_argument("log_file", help="Path to log file")
    p_red.add_argument("--json", action="store_true", help="Emit JSON output")

    p_est = sub.add_parser("estimate", help="Run pre-flight telemetry extraction and Nebius Token Factory cost estimate.")
    p_est.add_argument("log_file", help="Path to log file")
    p_est.add_argument("--no-image", action="store_true", help="Exclude visual tile tokens")

    p_ana = sub.add_parser("analyze", help="Send sanitized logs + optional visual evidence to Nebius Token Factory.")
    p_ana.add_argument("log_file", help="Path to log file")
    p_ana.add_argument("--image", help="Path to dashboard/architecture/UI screenshot (PNG/JPG)")
    p_ana.add_argument("--model", default=DEFAULT_MODEL, help=f"Nebius model ID (default: {DEFAULT_MODEL})")
    p_ana.add_argument("--dry-run", action="store_true", help="Print the exact Nebius Token Factory JSON payload without calling the API")

    p_srv = sub.add_parser("serve", help="Start local TraceLens workbench + Nebius Token Factory API proxy.")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)

    args = parser.parse_args(argv)

    if args.command == "redact":
        raw = Path(args.log_file).read_text(encoding="utf-8")
        res = redact_text(raw)
        if args.json:
            print(json.dumps(res.to_dict(), indent=2))
        else:
            print(res.sanitized_text)
        return 0

    if args.command == "estimate":
        raw = Path(args.log_file).read_text(encoding="utf-8")
        red = redact_text(raw)
        tel = analyze_logs(red.sanitized_text, has_image=not args.no_image)
        print(json.dumps({"redactions": red.total_redactions, "telemetry": tel.to_dict()}, indent=2))
        return 0

    if args.command == "analyze":
        raw = Path(args.log_file).read_text(encoding="utf-8")
        red = redact_text(raw)
        img_uri = encode_image_data_uri(args.image) if args.image else None
        tel = analyze_logs(red.sanitized_text, has_image=bool(img_uri))
        if args.dry_run:
            payload = build_nebius_payload(
                sanitized_logs=red.sanitized_text,
                telemetry=tel,
                image_data_uri=img_uri,
                model=args.model,
            )
            print(json.dumps({"endpoint": NEBIUS_CHAT_ENDPOINT, "payload": payload}, indent=2))
            return 0
        client = NebiusTokenFactoryClient()
        out = client.analyze_incident(
            sanitized_logs=red.sanitized_text,
            telemetry=tel,
            image_data_uri=img_uri,
            model=args.model,
        )
        print(json.dumps(out, indent=2))
        return 0

    if args.command == "serve":
        srv = create_server(host=args.host, port=args.port)
        print(f"TraceLens workbench running at http://{args.host}:{args.port} -> Nebius endpoint {NEBIUS_CHAT_ENDPOINT}")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
