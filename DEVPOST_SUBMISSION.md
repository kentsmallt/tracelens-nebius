# Devpost Submission Packet — Nebius AI Builder Hackathon

- **Hackathon:** Nebius AI Builder Hackathon (`https://nebiusaibuilderhackathon.devpost.com/`)
- **Eligibility Verified:** Taiwan explicitly listed in Official Rules §3 Eligible Countries (adult solo entrant: HAN JIANG / `kentsmallt`).
- **Deadline:** Thursday, March 11, 2027 @ 12:00pm PST (**Friday, March 12, 2027 04:00 Taipei UTC+8**).
- **Prize Tracks Targeted:**
  - Main Cash Prizes: Grand Prize ($20,000), 2nd ($15,000), 3rd ($10,000)
  - Partner Cash Track: **Best Use of NVIDIA — Nemotron 3.5 Super VL ($5,000 cash)**

---

## Exact Devpost Form Fields

### Project Name
`TraceLens`

### Tagline (<= 60 characters — 56 chars)
`Multimodal incident debugger on Nebius + Nemotron 3.5 VL`

### Built With (Tags)
`nebius-token-factory`, `nvidia-nemotron`, `python`, `javascript`, `html5-canvas`, `observability`, `sre`, `multimodal-ai`

### Public Code Repository URL (MIT License visible at root)
`https://github.com/kentsmallt/tracelens-nebius`

### Live Demo URL (GitHub Pages)
`https://kentsmallt.github.io/tracelens-nebius/`

---

## About the Project (Copy-Paste into Devpost)

### Inspiration
When a production outage hits at 2 AM, SREs never debug from plain text alone. They correlate a Grafana p99 latency cliff or Kubernetes GPU VRAM chart with thousands of lines of noisy logs—while worrying about accidentally pasting database passwords, JWTs, or AWS keys into a cloud LLM. We built **TraceLens** to unify visual telemetry and long-context logs into a single, privacy-safe forensic workflow powered directly by **Nebius Token Factory** and **NVIDIA Nemotron 3.5 Super VL**.

### What it does
TraceLens is a zero-dependency Python CLI, local API proxy, and interactive web workbench that:
1. **Scrubs secrets and PII locally** (PostgreSQL URLs, AWS keys, JWTs, Bearer tokens, PEM keys, emails) *before* any data is transmitted.
2. **Extracts deterministic pre-flight telemetry** (HTTP 5xx bursts, p50/p95/p99 latency percentiles, known outage signatures, and exact Nebius Token Factory token/USD cost against Nemotron 3.5 Super VL's 1M context window).
3. **Calls Nebius Token Factory directly** (`POST https://api.tokenfactory.nebius.com/v1/chat/completions`) using **`nvidia/Nemotron-3.5-Super-VL`** (121B) with multimodal `image_url` + sanitized logs, agentic local tool calling (`query_log_slice`, `check_runbook_rule`, `estimate_blast_radius`), and strict JSON Schema structured outputs.
4. **Produces an actionable Incident RCA** featuring a Visual ↔ Log Cross-Reference table, causal chain, copyable remediation commands, post-fix verification checks, and one-click Markdown postmortem export.

### How we built it
- **Backend & CLI (`tracelens/`):** Pure Python 3.10+ standard library (zero `pip install` friction) implementing the local redactor, telemetry analyzer, direct Nebius Token Factory HTTP client, multi-step tool loop, and local proxy server.
- **Interactive Workbench (`docs/`):** Vanilla HTML5/CSS/JS with live HTML5 Canvas telemetry rendering (3 realistic production outage scenarios plus custom PNG/JPG screenshot upload), real-time secret scrubbing preview, exact Nebius API payload & `curl` inspector, and instant walkthrough + live API modes.
- **Verification:** 20 automated unit, integration, mocked Nebius tool-loop, HTTP server, and CLI tests passing 100%.

### How we use Nebius Token Factory & NVIDIA Nemotron 3.5 Super VL
- **Hosting Provider:** Nebius Token Factory (`https://api.tokenfactory.nebius.com/v1/chat/completions`), called directly without any third-party router.
- **Model Version:** `nvidia/Nemotron-3.5-Super-VL` (121B multimodal vision-language reasoning model, 1M context window).
- **Contribution:** Nemotron 3.5 Super VL bridges visual dashboard anomalies (latency spikes, VRAM saturation, 401 heatmaps) with long-context log lines, invokes local SRE guardrail tools, and returns schema-validated remediation runbooks.

---

## Remaining Steps Before Final Devpost Submit (Deadline 2027-03-12 04:00 Taipei)
1. **Claim free Nebius Builder Program credits** ($25 Token Factory + $25 AI Cloud, approval ~2 business days) using `0xnut6@mail.grokbot.com` to capture a live end-to-end Nemotron 3.5 Super VL API response during demo recording.
2. **Record & upload a <= 3-minute public YouTube demo video** walking through the live workbench, local CLI, secret scrubbing, and direct Nebius Token Factory `nvidia/Nemotron-3.5-Super-VL` execution (with audio explaining Nebius + Nemotron usage).
3. **Submit on Devpost** at `https://nebiusaibuilderhackathon.devpost.com/` selecting the **NVIDIA Track: Best Use of Nemotron 3.5 Super VL** partner option.
