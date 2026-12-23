"""Local TraceLens HTTP server: serves the web workbench and proxies /api/analyze to Nebius Token Factory."""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

from . import DEFAULT_MODEL, NEBIUS_CHAT_ENDPOINT
from .analyzer import analyze_logs
from .nebius_client import NebiusTokenFactoryClient, build_nebius_payload
from .redactor import redact_text


def make_handler(docs_dir: Path):
    class TraceLensHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(docs_dir), **kwargs)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.end_headers()

        def do_GET(self) -> None:
            if self.path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "service": "tracelens-nebius",
                        "endpoint": NEBIUS_CHAT_ENDPOINT,
                        "default_model": DEFAULT_MODEL,
                        "env_api_key_configured": bool(os.environ.get("NEBIUS_API_KEY")),
                    },
                )
                return
            super().do_GET()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
                return

            if self.path == "/api/preflight":
                logs = str(body.get("logs", ""))
                has_image = bool(body.get("has_image", True))
                red = redact_text(logs)
                tel = analyze_logs(red.sanitized_text, has_image=has_image)
                payload = build_nebius_payload(
                    sanitized_logs=red.sanitized_text,
                    telemetry=tel,
                    image_data_uri=body.get("image_data_uri"),
                    model=str(body.get("model", DEFAULT_MODEL)),
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "redaction": red.to_dict(),
                        "telemetry": tel.to_dict(),
                        "nebius_payload": payload,
                    },
                )
                return

            if self.path == "/api/analyze":
                logs = str(body.get("logs", ""))
                api_key = str(body.get("api_key") or os.environ.get("NEBIUS_API_KEY") or "")
                model = str(body.get("model") or DEFAULT_MODEL)
                image_data_uri = body.get("image_data_uri")
                question = str(
                    body.get("question")
                    or "Correlate the visual evidence with the logs and produce a structured root-cause analysis and remediation runbook."
                )
                red = redact_text(logs)
                tel = analyze_logs(red.sanitized_text, has_image=bool(image_data_uri))
                if not api_key:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Missing Nebius API key. Set NEBIUS_API_KEY or pass api_key in request."},
                    )
                    return
                try:
                    client = NebiusTokenFactoryClient(api_key=api_key)
                    result = client.analyze_incident(
                        sanitized_logs=red.sanitized_text,
                        telemetry=tel,
                        image_data_uri=image_data_uri,
                        question=question,
                        model=model,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "redaction": red.to_dict(),
                            "telemetry": tel.to_dict(),
                            "result": result,
                        },
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {self.path}"})

    return TraceLensHandler


def create_server(host: str = "127.0.0.1", port: int = 8765, docs_dir: Path | None = None) -> ThreadingHTTPServer:
    resolved_docs = docs_dir or (Path(__file__).resolve().parent.parent / "docs")
    return ThreadingHTTPServer((host, port), make_handler(resolved_docs))
