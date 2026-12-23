# TraceLens — Multimodal Visual Incident & Architecture Forensic Debugger

> Built for the **Nebius AI Builder Hackathon** · Targeting the **Grand Prize** & **NVIDIA Track: Best Use of Nemotron 3.5 Super VL**

**Live Interactive Workbench:** [https://kentsmallt.github.io/tracelens-nebius/](https://kentsmallt.github.io/tracelens-nebius/)

![TraceLens Multimodal Incident Workbench](assets/01-workbench-hero.png)

During production incidents, engineers rarely debug from text logs alone—they stare at Grafana latency cliffs, Kubernetes GPU VRAM charts, flamegraphs, or broken UI screenshots alongside thousands of lines of noisy logs full of leaked credentials.

**TraceLens** pairs a deterministic **local pre-flight forensic engine** (secret/PII redaction, latency percentile extraction, signature detection, and Nebius token/cost budgeting) with direct multimodal reasoning on **Nebius Token Factory** using **NVIDIA Nemotron 3.5 Super VL** (`nvidia/Nemotron-3.5-Super-VL`, 121B parameters, 1M context window).

---

## How TraceLens Uses Nebius Token Factory & NVIDIA Nemotron 3.5 Super VL

- **Direct Nebius Token Factory API (No Third-Party Routers):** Calls `POST https://api.tokenfactory.nebius.com/v1/chat/completions` directly using Python standard library `urllib.request` (zero external runtime dependencies) or directly from the browser workbench.
- **Model:** `nvidia/Nemotron-3.5-Super-VL` hosted on Nebius Token Factory serverless endpoint (`$0.30 / 1M input`, `$0.06 / 1M cached`, `$0.90 / 1M output`, `1M context window`).
- **Four Multimodal Capabilities Combined:**
  1. **Visual Understanding (`image_url`):** Ingests dashboard, VRAM, or architecture screenshots alongside logs to produce explicit **Visual ↔ Log Cross-References**.
  2. **1M Long-Context Telemetry:** Displays real-time context utilization and USD cost budget against Nemotron 3.5 Super VL's 1,000,000-token window.
  3. **Agentic Tool Calling (`tools`):** Executes deterministic local forensic tools (`query_log_slice`, `check_runbook_rule`, `estimate_blast_radius`) in a multi-step reasoning loop.
  4. **Strict Structured Outputs (`response_format: json_schema`):** Enforces machine-verifiable Incident RCA JSON (severity, confidence, causal chain, copyable remediation commands, and post-fix verification checks).
- **Local-First Security:** Scrubs PostgreSQL passwords, AWS keys, JWTs, Bearer tokens, PEM private keys, and customer emails *before* any byte leaves your machine.

---

## Quick Start (Zero External Dependencies — Python 3.10+)

```bash
git clone https://github.com/kentsmallt/tracelens-nebius.git
cd tracelens-nebius

# 1. Run the full automated test suite (20 tests, pure stdlib)
python3 -m unittest discover -s tests -v

# 2. Scrub secrets & estimate Nebius Token Factory cost locally
python3 -m tracelens estimate examples/checkout_incident.log

# 3. Inspect the exact Nebius Token Factory JSON payload (dry-run, no key needed)
python3 -m tracelens analyze examples/checkout_incident.log --dry-run

# 4. Run live multimodal RCA directly against Nebius Token Factory
export NEBIUS_API_KEY="your-nebius-token-factory-key"
python3 -m tracelens analyze examples/checkout_incident.log --image docs/screenshot.png

# 5. Launch the local web workbench + CORS-free Nebius Token Factory proxy
python3 -m tracelens serve --port 8765
# Open http://127.0.0.1:8765
```

---

## Architecture

```
[Dashboard / UI Screenshot]  +  [Raw Prod Logs / Stack Traces]
             |                                |
             v                                v
   Base64 image_url URI         tracelens/redactor.py (Local Secret/PII Scrub)
             |                                |
             |                  tracelens/analyzer.py (p50/p95/p99, 5xx, Cost Budget)
             +---------------+----------------+
                             v
     Direct POST https://api.tokenfactory.nebius.com/v1/chat/completions
                  Model: nvidia/Nemotron-3.5-Super-VL
         (Multimodal Vision + 1M Context + Tools + JSON Schema)
                             |
                             v
    [Visual <-> Log Cross-Reference] + [Agentic Tool Trace] + [Remediation Runbook]
```

## Project Structure

- `tracelens/redactor.py` — Local regex secret & PII scrubber (7 rule families + redaction ledger)
- `tracelens/analyzer.py` — Deterministic log parser, latency percentiles, signature detector, Nebius pricing calculator
- `tracelens/nebius_client.py` — Direct Nebius Token Factory client, Nemotron 3.5 Super VL payload builder, local tool loop
- `tracelens/server.py` — Local HTTP workbench + `/api/health`, `/api/preflight`, `/api/analyze` proxy
- `tracelens/cli.py` — CLI entry point (`redact`, `estimate`, `analyze`, `serve`)
- `docs/` — Static interactive web workbench hosted on GitHub Pages
- `tests/test_tracelens.py` — 20 automated unit, integration, HTTP server, and CLI tests

## License

MIT License — see [LICENSE](LICENSE).
