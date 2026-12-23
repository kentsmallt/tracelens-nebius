"""Direct Nebius Token Factory API client for NVIDIA Nemotron 3.5 Super VL.

Calls https://api.tokenfactory.nebius.com/v1/chat/completions directly with zero third-party routers.
Supports multimodal (text + image_url), strict JSON schema structured outputs, and agentic tool calls.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import DEFAULT_MODEL, NEBIUS_CHAT_ENDPOINT
from .analyzer import PreflightTelemetry

RCA_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "tracelens_incident_rca",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "incident_title",
                "severity",
                "confidence",
                "executive_summary",
                "visual_log_correlations",
                "root_cause_chain",
                "remediation_steps",
                "verification_checks",
            ],
            "properties": {
                "incident_title": {"type": "string"},
                "severity": {"type": "string", "enum": ["SEV-1", "SEV-2", "SEV-3", "INFO"]},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "executive_summary": {"type": "string"},
                "visual_log_correlations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["visual_cue", "log_evidence", "inference"],
                        "properties": {
                            "visual_cue": {"type": "string"},
                            "log_evidence": {"type": "string"},
                            "inference": {"type": "string"},
                        },
                    },
                },
                "root_cause_chain": {"type": "array", "items": {"type": "string"}},
                "remediation_steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["priority", "action", "command", "expected_effect"],
                        "properties": {
                            "priority": {"type": "string", "enum": ["IMMEDIATE", "SHORT_TERM", "PREVENTIVE"]},
                            "action": {"type": "string"},
                            "command": {"type": "string"},
                            "expected_effect": {"type": "string"},
                        },
                    },
                },
                "verification_checks": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
}

AGENT_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "query_log_slice",
            "description": "Search sanitized incident logs for lines matching a keyword or error code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "Case-insensitive substring to search"},
                    "max_lines": {"type": "integer", "description": "Maximum matching lines to return", "default": 5},
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_runbook_rule",
            "description": "Retrieve SRE remediation guardrails for a detected signature (e.g. DB_POOL_EXHAUSTED, CUDA_OOM, AUTH_CLOCK_SKEW).",
            "parameters": {
                "type": "object",
                "properties": {
                    "signature": {"type": "string", "description": "Incident signature identifier"},
                },
                "required": ["signature"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "estimate_blast_radius",
            "description": "Compute affected error rate and severity tier from observed HTTP 5xx counts and p99 latency.",
            "parameters": {
                "type": "object",
                "properties": {
                    "http_5xx_count": {"type": "integer"},
                    "p99_ms": {"type": "number"},
                },
                "required": ["http_5xx_count", "p99_ms"],
            },
        },
    },
]

RUNBOOK_KB: Dict[str, Dict[str, Any]] = {
    "DB_POOL_EXHAUSTED": {
        "owner": "Database & Platform SRE",
        "immediate_guardrail": "Enable PgBouncer transaction pooling, cap per-pod pool size <= 15, and terminate idle-in-transaction sessions > 30s.",
        "rollback_trigger": "503 rate remains > 1% after 3 minutes",
    },
    "CUDA_OOM": {
        "owner": "ML Inference Infra",
        "immediate_guardrail": "Reduce max_batch_tokens and gpu_memory_utilization to 0.85, cordon affected GPU node, and enable KV-cache preemption.",
        "rollback_trigger": "Pod restart count increases within 2 minutes",
    },
    "AUTH_CLOCK_SKEW": {
        "owner": "Identity & Edge Gateway",
        "immediate_guardrail": "Force NTP/chrony sync on edge nodes and temporarily allow 30s JWT leeway during rollout.",
        "rollback_trigger": "401 rate exceeds 0.5% on /v1/auth/verify",
    },
    "UPSTREAM_503": {
        "owner": "Edge & Service Mesh SRE",
        "immediate_guardrail": "Shed non-critical traffic at ingress, inspect upstream circuit breakers, and verify health-check timeouts.",
        "rollback_trigger": "p99 > 2500ms for 2 consecutive intervals",
    },
}


def encode_image_data_uri(image_path: str | Path) -> str:
    """Encode a local image file as a base64 data URI for Nemotron 3.5 Super VL."""
    p = Path(image_path)
    mime, _ = mimetypes.guess_type(str(p))
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def execute_local_tool(tool_name: str, arguments: Dict[str, Any], sanitized_logs: str) -> Dict[str, Any]:
    """Execute one of TraceLens's deterministic local forensic tools."""
    if tool_name == "query_log_slice":
        kw = str(arguments.get("keyword", "")).lower()
        max_lines = int(arguments.get("max_lines", 5))
        matches = [ln for ln in sanitized_logs.splitlines() if kw in ln.lower()][:max_lines]
        return {"tool": tool_name, "keyword": kw, "match_count": len(matches), "matches": matches}

    if tool_name == "check_runbook_rule":
        sig = str(arguments.get("signature", "")).upper()
        entry = RUNBOOK_KB.get(
            sig,
            {
                "owner": "On-Call SRE",
                "immediate_guardrail": "Capture heap/thread dump, verify recent deploys, and prepare canary rollback.",
                "rollback_trigger": "Error budget burn > 5x for 5m",
            },
        )
        return {"tool": tool_name, "signature": sig, "runbook": entry}

    if tool_name == "estimate_blast_radius":
        c5xx = int(arguments.get("http_5xx_count", 0))
        p99 = float(arguments.get("p99_ms", 0.0))
        if c5xx >= 10 or p99 >= 3000:
            tier = "SEV-1"
        elif c5xx >= 3 or p99 >= 1000:
            tier = "SEV-2"
        else:
            tier = "SEV-3"
        return {
            "tool": tool_name,
            "http_5xx_count": c5xx,
            "p99_ms": p99,
            "recommended_severity": tier,
            "customer_impact": "High checkout/API degradation" if tier == "SEV-1" else "Localized elevated latency",
        }

    return {"tool": tool_name, "error": f"Unknown tool: {tool_name}"}


def build_nebius_payload(
    sanitized_logs: str,
    telemetry: PreflightTelemetry,
    image_data_uri: Optional[str] = None,
    question: str = "Correlate the visual evidence with the logs and produce a structured root-cause analysis and remediation runbook.",
    model: str = DEFAULT_MODEL,
    include_tools: bool = True,
    structured_output: bool = True,
    max_tokens: int = 1600,
) -> Dict[str, Any]:
    """Build a spec-exact Nebius Token Factory /v1/chat/completions request payload."""
    system_prompt = (
        "You are TraceLens, an expert Site Reliability & Distributed Systems forensic investigator "
        "running on NVIDIA Nemotron 3.5 Super VL via Nebius Token Factory. "
        "Cross-reference visual evidence (dashboards, flamegraphs, architecture diagrams, UI screenshots) "
        "with sanitized production logs. Be concrete, cite exact timestamps/metrics, and never fabricate evidence."
    )

    user_content: List[Dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"TASK: {question}\n\n"
                f"PRE-FLIGHT TELEMETRY SUMMARY:\n{json.dumps(telemetry.to_dict(), indent=2)}\n\n"
                f"SANITIZED LOGS / TRACE:\n{sanitized_logs}"
            ),
        }
    ]
    if image_data_uri:
        user_content.append({
            "type": "image_url",
            "image_url": {"url": image_data_uri},
        })

    payload: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.15,
        "max_tokens": max_tokens,
        "store": False,
    }
    if include_tools:
        payload["tools"] = AGENT_TOOLS
        payload["tool_choice"] = "auto"
    if structured_output:
        payload["response_format"] = RCA_RESPONSE_SCHEMA
    return payload


class NebiusTokenFactoryClient:
    """Direct HTTP client for Nebius Token Factory (no external dependencies)."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        endpoint: str = NEBIUS_CHAT_ENDPOINT,
        timeout_s: float = 90.0,
        transport: Optional[Callable[[str, Dict[str, str], Dict[str, Any]], Dict[str, Any]]] = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("NEBIUS_API_KEY", "")
        self.endpoint = endpoint
        self.timeout_s = timeout_s
        self._transport = transport

    def _post(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.api_key and self._transport is None:
            raise ValueError("NEBIUS_API_KEY is required to call Nebius Token Factory directly.")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "TraceLens-Nebius/1.0.0",
        }
        if self._transport is not None:
            return self._transport(self.endpoint, headers, payload)

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Nebius Token Factory HTTP {exc.code}: {body[:500]}") from exc

    def analyze_incident(
        self,
        sanitized_logs: str,
        telemetry: PreflightTelemetry,
        image_data_uri: Optional[str] = None,
        question: str = "Correlate the visual evidence with the logs and produce a structured root-cause analysis and remediation runbook.",
        model: str = DEFAULT_MODEL,
        max_tool_rounds: int = 2,
    ) -> Dict[str, Any]:
        """Run multimodal RCA with optional multi-step local tool execution on Nebius Token Factory."""
        payload = build_nebius_payload(
            sanitized_logs=sanitized_logs,
            telemetry=telemetry,
            image_data_uri=image_data_uri,
            question=question,
            model=model,
            include_tools=True,
            structured_output=True,
        )
        tool_trace: List[Dict[str, Any]] = []
        messages = list(payload["messages"])

        for _ in range(max_tool_rounds + 1):
            payload["messages"] = messages
            resp = self._post(payload)
            choice = resp["choices"][0]
            msg = choice["message"]
            tool_calls = msg.get("tool_calls") or []

            if not tool_calls:
                raw_content = msg.get("content", "")
                try:
                    parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
                except json.JSONDecodeError:
                    parsed = {"raw_response": raw_content}
                return {
                    "endpoint": self.endpoint,
                    "model": model,
                    "usage": resp.get("usage", {}),
                    "tool_trace": tool_trace,
                    "rca": parsed,
                }

            messages.append(msg)
            for tc in tool_calls:
                fn = tc["function"]
                fn_name = fn["name"]
                fn_args = json.loads(fn.get("arguments") or "{}")
                result = execute_local_tool(fn_name, fn_args, sanitized_logs)
                tool_trace.append({"id": tc.get("id", ""), "name": fn_name, "arguments": fn_args, "result": result})
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id", ""),
                    "name": fn_name,
                    "content": json.dumps(result),
                })

        raise RuntimeError("Exceeded max tool-call rounds without final structured RCA.")
