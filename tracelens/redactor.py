"""Deterministic secret and PII redactor executed locally before cloud inference."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Tuple

REDACTION_RULES: List[Tuple[str, re.Pattern[str], str]] = [
    (
        "PEM_PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED:PEM_PRIVATE_KEY]",
    ),
    (
        "AWS_ACCESS_KEY",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "[REDACTED:AWS_ACCESS_KEY]",
    ),
    (
        "JWT_TOKEN",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED:JWT_TOKEN]",
    ),
    (
        "BEARER_TOKEN",
        re.compile(r"(?i)(Authorization\s*[:=]\s*Bearer\s+)([A-Za-z0-9._~+/-]{12,}=*)"),
        r"\1[REDACTED:BEARER_TOKEN]",
    ),
    (
        "GENERIC_API_KEY",
        re.compile(r"""(?i)\b((?:api[_-]?key|secret[_-]?key|nebius[_-]?api[_-]?key|token|password)\s*[:=]\s*["']?)([A-Za-z0-9_\-.]{12,})(["']?)"""),
        r"\1[REDACTED:SECRET]\3",
    ),
    (
        "DB_CONNECTION_CRED",
        re.compile(r"((?:postgres|postgresql|mysql|redis|mongodb(?:\+srv)?)://[^:\s/]+:)([^@\s/]+)(@)"),
        r"\1[REDACTED:DB_PASS]\3",
    ),
    (
        "EMAIL_ADDRESS",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED:EMAIL]",
    ),
]


@dataclass
class RedactionFinding:
    rule: str
    count: int
    samples: List[str] = field(default_factory=list)


@dataclass
class RedactionResult:
    sanitized_text: str
    total_redactions: int
    findings: List[RedactionFinding]

    def to_dict(self) -> dict:
        return {
            "sanitized_text": self.sanitized_text,
            "total_redactions": self.total_redactions,
            "findings": [
                {"rule": f.rule, "count": f.count, "samples": f.samples}
                for f in self.findings
            ],
        }


def _mask_preview(raw: str) -> str:
    if len(raw) <= 8:
        return "***"
    return f"{raw[:4]}...{raw[-3:]}"


def redact_text(text: str) -> RedactionResult:
    """Scrub secrets and PII locally before transmitting logs to Nebius Token Factory."""
    current = text
    findings: List[RedactionFinding] = []
    total = 0

    for rule_name, pattern, replacement in REDACTION_RULES:
        matches = list(pattern.finditer(current))
        if not matches:
            continue
        samples = [_mask_preview(m.group(0)) for m in matches[:3]]
        current, n = pattern.subn(replacement, current)
        if n > 0:
            total += n
            findings.append(RedactionFinding(rule=rule_name, count=n, samples=samples))

    return RedactionResult(
        sanitized_text=current,
        total_redactions=total,
        findings=findings,
    )
