"""Comprehensive automated test suite for TraceLens (Nebius Token Factory + Nemotron 3.5 Super VL)."""

from __future__ import annotations

import base64
import io
import json
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

from tracelens import DEFAULT_MODEL, NEBIUS_CHAT_ENDPOINT
from tracelens.analyzer import analyze_logs, estimate_tokens_and_cost
from tracelens.cli import main as cli_main
from tracelens.nebius_client import (
    NebiusTokenFactoryClient,
    build_nebius_payload,
    encode_image_data_uri,
    execute_local_tool,
)
from tracelens.redactor import redact_text
from tracelens.server import create_server


SAMPLE_LOG = """2026-12-23T14:21:02.114Z INFO  [checkout-api] db=postgresql://app_rw:Sup3rS3cretDbPass!@pg-prod.internal:5432/orders latency=48ms status=200
2026-12-23T14:21:44.892Z WARN  [pgbouncer] pool=orders_tx active=94/100 waiting=18 client_wait_latency=420ms
2026-12-23T14:22:01.005Z ERROR [checkout-api] Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyXzkwMjEifQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c
2026-12-23T14:22:01.318Z ERROR [checkout-api] timeout acquiring connection from pool orders_tx (max_connections=100) duration=3120ms status=503 customer=alice.chen@example.com
2026-12-23T14:22:02.041Z ERROR [checkout-api] aws_key=AKIAIOSFODNN7EXAMPLE upstream timed out after duration=4480ms HTTP/1.1 503 Service Unavailable
2026-12-23T14:22:04.102Z FATAL [ingress-envoy] circuit breaker open for cluster checkout-api p99=4820ms status=503
"""


class TestRedactor(unittest.TestCase):
    def test_redacts_db_password(self) -> None:
        res = redact_text("db=postgresql://app_rw:MySecretPass99@host:5432/db")
        self.assertNotIn("MySecretPass99", res.sanitized_text)
        self.assertIn("[REDACTED:DB_PASS]", res.sanitized_text)

    def test_redacts_aws_key(self) -> None:
        res = redact_text("aws_key=AKIAIOSFODNN7EXAMPLE")
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", res.sanitized_text)
        self.assertIn("[REDACTED:AWS_ACCESS_KEY]", res.sanitized_text)

    def test_redacts_jwt_and_bearer(self) -> None:
        res = redact_text("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U")
        self.assertNotIn("dozjgNryP4J3jVmNHl0w5N", res.sanitized_text)
        self.assertGreaterEqual(res.total_redactions, 1)

    def test_redacts_pem_private_key(self) -> None:
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEAtest\n-----END RSA PRIVATE KEY-----"
        res = redact_text(pem)
        self.assertEqual(res.sanitized_text, "[REDACTED:PEM_PRIVATE_KEY]")

    def test_redacts_email(self) -> None:
        res = redact_text("customer=alice.chen@example.com")
        self.assertNotIn("alice.chen@example.com", res.sanitized_text)
        self.assertIn("[REDACTED:EMAIL]", res.sanitized_text)

    def test_sample_log_scrubs_all_secrets(self) -> None:
        res = redact_text(SAMPLE_LOG)
        self.assertEqual(res.total_redactions, 4)
        for leak in ("Sup3rS3cretDbPass!", "AKIAIOSFODNN7EXAMPLE", "alice.chen@example.com", "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV"):
            self.assertNotIn(leak, res.sanitized_text)


class TestAnalyzer(unittest.TestCase):
    def test_extracts_errors_and_http_codes(self) -> None:
        tel = analyze_logs(SAMPLE_LOG, has_image=True)
        self.assertEqual(tel.total_lines, 6)
        self.assertEqual(tel.error_lines, 4)
        self.assertEqual(tel.warn_lines, 1)
        self.assertEqual(tel.http_error_counts.get("503"), 3)

    def test_computes_latency_percentiles(self) -> None:
        tel = analyze_logs(SAMPLE_LOG, has_image=True)
        self.assertIsNotNone(tel.p50_ms)
        self.assertIsNotNone(tel.p95_ms)
        self.assertIsNotNone(tel.p99_ms)
        self.assertEqual(tel.max_ms, 4820.0)
        self.assertGreaterEqual(tel.p99_ms or 0, tel.p50_ms or 0)

    def test_detects_known_signatures(self) -> None:
        tel = analyze_logs(SAMPLE_LOG, has_image=True)
        self.assertIn("DB_POOL_EXHAUSTED", tel.detected_signatures)
        self.assertIn("UPSTREAM_503", tel.detected_signatures)

    def test_detects_cuda_oom_and_seconds_latency(self) -> None:
        log = "2026-12-23T18:05:24Z ERROR CUDA out of memory OOMKilled exit code 137 duration=3.5s status=503"
        tel = analyze_logs(log, has_image=False)
        self.assertIn("CUDA_OOM", tel.detected_signatures)
        self.assertEqual(tel.max_ms, 3500.0)

    def test_cost_estimator_reflects_image_tokens_and_caching(self) -> None:
        with_img = estimate_tokens_and_cost("x" * 4000, has_image=True)
        no_img = estimate_tokens_and_cost("x" * 4000, has_image=False)
        self.assertEqual(with_img["input_tokens"] - no_img["input_tokens"], 1024)
        self.assertLess(with_img["estimated_cached_cost_usd"], with_img["estimated_cost_usd"])
        self.assertGreater(with_img["context_utilization_pct"], 0)


class TestNebiusClient(unittest.TestCase):
    def test_constants_point_directly_to_nebius_token_factory(self) -> None:
        self.assertEqual(NEBIUS_CHAT_ENDPOINT, "https://api.tokenfactory.nebius.com/v1/chat/completions")
        self.assertEqual(DEFAULT_MODEL, "nvidia/Nemotron-3.5-Super-VL")

    def test_payload_includes_multimodal_image_tools_and_schema(self) -> None:
        red = redact_text(SAMPLE_LOG)
        tel = analyze_logs(red.sanitized_text, has_image=True)
        payload = build_nebius_payload(
            sanitized_logs=red.sanitized_text,
            telemetry=tel,
            image_data_uri="data:image/png;base64,iVBORw0KGgo=",
        )
        self.assertEqual(payload["model"], "nvidia/Nemotron-3.5-Super-VL")
        user_parts = payload["messages"][1]["content"]
        self.assertEqual(len(user_parts), 2)
        self.assertEqual(user_parts[1]["type"], "image_url")
        self.assertEqual(len(payload["tools"]), 3)
        self.assertEqual(payload["response_format"]["type"], "json_schema")

    def test_encode_image_data_uri(self) -> None:
        png_1x1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(png_1x1)
            path = Path(tf.name)
        try:
            uri = encode_image_data_uri(path)
            self.assertTrue(uri.startswith("data:image/png;base64,"))
        finally:
            path.unlink(missing_ok=True)

    def test_local_tools_execute_deterministically(self) -> None:
        r1 = execute_local_tool("query_log_slice", {"keyword": "503", "max_lines": 2}, SAMPLE_LOG)
        self.assertEqual(r1["match_count"], 2)
        r2 = execute_local_tool("check_runbook_rule", {"signature": "CUDA_OOM"}, SAMPLE_LOG)
        self.assertIn("gpu_memory_utilization", r2["runbook"]["immediate_guardrail"])
        r3 = execute_local_tool("estimate_blast_radius", {"http_5xx_count": 12, "p99_ms": 4500}, SAMPLE_LOG)
        self.assertEqual(r3["recommended_severity"], "SEV-1")

    def test_multistep_tool_call_loop_with_mock_nebius_transport(self) -> None:
        calls = []

        def fake_transport(url: str, headers: dict, payload: dict) -> dict:
            calls.append((url, headers["Authorization"], len(payload["messages"])))
            if len(calls) == 1:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "check_runbook_rule",
                                            "arguments": json.dumps({"signature": "DB_POOL_EXHAUSTED"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 40},
                }
            final_rca = {
                "incident_title": "PgBouncer Pool Exhaustion",
                "severity": "SEV-1",
                "confidence": 0.96,
                "executive_summary": "Pool hit 100/100.",
                "visual_log_correlations": [],
                "root_cause_chain": ["Leaked transactions"],
                "remediation_steps": [],
                "verification_checks": ["0 waiting clients"],
            }
            return {
                "choices": [{"message": {"role": "assistant", "content": json.dumps(final_rca)}}],
                "usage": {"prompt_tokens": 620, "completion_tokens": 180},
            }

        client = NebiusTokenFactoryClient(api_key="test-key", transport=fake_transport)
        red = redact_text(SAMPLE_LOG)
        tel = analyze_logs(red.sanitized_text, has_image=False)
        out = client.analyze_incident(red.sanitized_text, tel)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], NEBIUS_CHAT_ENDPOINT)
        self.assertEqual(calls[0][1], "Bearer test-key")
        self.assertEqual(len(out["tool_trace"]), 1)
        self.assertEqual(out["tool_trace"][0]["name"], "check_runbook_rule")
        self.assertEqual(out["rca"]["severity"], "SEV-1")


class TestServerAndCLI(unittest.TestCase):
    def test_server_health_and_preflight(self) -> None:
        srv = create_server(host="127.0.0.1", port=0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
                health = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["default_model"], "nvidia/Nemotron-3.5-Super-VL")

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/preflight",
                data=json.dumps({"logs": SAMPLE_LOG, "has_image": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                pre = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(pre["redaction"]["total_redactions"], 4)
            self.assertEqual(pre["nebius_payload"]["model"], "nvidia/Nemotron-3.5-Super-VL")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_cli_redact_estimate_and_dry_run(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8") as tf:
            tf.write(SAMPLE_LOG)
            log_path = Path(tf.name)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["redact", str(log_path), "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["total_redactions"], 4)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(["estimate", str(log_path)])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(buf2.getvalue())["telemetry"]["max_ms"], 4820.0)

            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                rc3 = cli_main(["analyze", str(log_path), "--dry-run"])
            self.assertEqual(rc3, 0)
            dry = json.loads(buf3.getvalue())
            self.assertEqual(dry["endpoint"], NEBIUS_CHAT_ENDPOINT)
            self.assertEqual(dry["payload"]["model"], DEFAULT_MODEL)
        finally:
            log_path.unlink(missing_ok=True)



    def test_analyzer_empty_logs_safe(self) -> None:
        tel = analyze_logs("", has_image=False)
        self.assertEqual(tel.total_lines, 0)
        self.assertIsNone(tel.p99_ms)

    def test_client_missing_api_key_raises(self) -> None:
        client = NebiusTokenFactoryClient(api_key="")
        tel = analyze_logs("INFO ok", has_image=False)
        with self.assertRaises(ValueError):
            client.analyze_incident("INFO ok", tel)


if __name__ == "__main__":
    unittest.main()
