(function () {
  const NEBIUS_ENDPOINT = "https://api.tokenfactory.nebius.com/v1/chat/completions";
  const MODEL_ID = "nvidia/Nemotron-3.5-Super-VL";

  const SCENARIOS = {
    checkout_503: {
      badge: "Grafana + PgBouncer Pool",
      caption: "Checkout API p99 latency & PostgreSQL PgBouncer pool saturation dashboard.",
      rawLogs: [
        "2026-12-23T14:21:02.114Z INFO  [checkout-api] pod=checkout-7f9b8c db=postgresql://app_rw:Sup3rS3cretDbPass!@pg-prod.internal:5432/orders latency=48ms status=200",
        "2026-12-23T14:21:44.892Z WARN  [pgbouncer] pool=orders_tx active=94/100 waiting=18 client_wait_latency=420ms",
        "2026-12-23T14:22:01.005Z ERROR [checkout-api] Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyXzkwMjEifQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
        "2026-12-23T14:22:01.318Z ERROR [checkout-api] timeout acquiring connection from pool orders_tx (max_connections=100) duration=3120ms status=503 customer=alice.chen@example.com",
        "2026-12-23T14:22:02.041Z ERROR [checkout-api] aws_key=AKIAIOSFODNN7EXAMPLE upstream timed out after duration=4480ms HTTP/1.1 503 Service Unavailable",
        "2026-12-23T14:22:03.519Z ERROR [checkout-api] timeout acquiring connection from pool orders_tx duration=4820ms status=503",
        "2026-12-23T14:22:04.102Z FATAL [ingress-envoy] circuit breaker open for cluster checkout-api p99=4820ms status=503",
        "2026-12-23T14:22:05.887Z ERROR [checkout-api] idle-in-transaction session count=61 held by deploy sha=9f3a1c2 (missing tx.commit in promo_coupon_hook) duration=4910ms status=503"
      ].join("\n"),
      chart: {
        title: "checkout-api · p99 Latency (ms) vs PgBouncer Active Pool (%)",
        seriesA: [48, 52, 61, 88, 210, 420, 1450, 3120, 4480, 4820, 4910, 4760],
        seriesB: [28, 30, 34, 42, 64, 94, 100, 100, 100, 100, 100, 100],
        callouts: [
          { x: 465, y: 122, w: 185, h: 60, label: "Pool hits 100/100 @ 14:22:01" },
          { x: 655, y: 66, w: 195, h: 62, label: "p99 spikes to 4,910ms + 503s" }
        ]
      },
      walkthroughRca: {
        incident_title: "Checkout API 503 Cascade Caused by PgBouncer Connection Pool Starvation",
        severity: "SEV-1",
        confidence: 0.96,
        executive_summary: "At 14:22:01Z, deploy sha=9f3a1c2 leaked 61 idle-in-transaction PostgreSQL sessions inside promo_coupon_hook, saturating the 100-connection PgBouncer pool and driving checkout-api p99 latency from 48ms to 4,910ms with Envoy 503 circuit-breaking.",
        visual_log_correlations: [
          {
            visual_cue: "Amber PgBouncer utilization line flatlines at 100% starting at tick 7 (14:22:01Z).",
            log_evidence: "14:22:01.318Z ERROR timeout acquiring connection from pool orders_tx (max_connections=100)",
            inference: "Pool exhaustion precedes the 503 burst by <1s, confirming DB connection starvation rather than payment gateway outage."
          },
          {
            visual_cue: "Cyan p99 latency curve jumps vertically from 420ms to 4,820ms-4,910ms.",
            log_evidence: "14:22:04.102Z FATAL [ingress-envoy] circuit breaker open for cluster checkout-api p99=4820ms status=503",
            inference: "Connection acquisition waits hit the 3-5s timeout ceiling, tripping Envoy upstream circuit breaker."
          },
          {
            visual_cue: "Sustained saturation plateau with zero recovery across ticks 7-12.",
            log_evidence: "14:22:05.887Z ERROR idle-in-transaction session count=61 held by deploy sha=9f3a1c2",
            inference: "Sessions are leaked indefinitely due to a missing tx.commit()/rollback() path in promo_coupon_hook."
          }
        ],
        root_cause_chain: [
          "Deploy sha=9f3a1c2 introduced promo_coupon_hook without closing DB transactions on early-return branches.",
          "61 PostgreSQL sessions accumulated in idle-in-transaction state, consuming >60% of the 100-slot PgBouncer pool.",
          "Normal checkout traffic filled the remaining slots at 14:22:01Z, queuing incoming requests until 3-5s timeouts expired.",
          "Ingress Envoy tripped its 503 circuit breaker once p99 crossed 4,800ms, causing customer-facing checkout outages."
        ],
        remediation_steps: [
          {
            priority: "IMMEDIATE",
            action: "Terminate leaked idle-in-transaction sessions > 30s to restore pool headroom immediately.",
            command: "psql -c \"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE state = 'idle in transaction' AND now() - state_change > interval '30 seconds';\"",
            expected_effect: "Frees ~61 connections within 2 seconds and drops PgBouncer wait queue to 0."
          },
          {
            priority: "IMMEDIATE",
            action: "Roll back checkout-api deployment sha=9f3a1c2 to last known good release.",
            command: "kubectl rollout undo deployment/checkout-api -n prod",
            expected_effect: "Stops new idle-in-transaction leaks and closes Envoy circuit breaker within 60s."
          },
          {
            priority: "PREVENTIVE",
            action: "Enforce idle_in_transaction_session_timeout at PostgreSQL role level.",
            command: "ALTER ROLE app_rw SET idle_in_transaction_session_timeout = '15s';",
            expected_effect: "Prevents future transaction leaks from saturating PgBouncer."
          }
        ],
        verification_checks: [
          "PgBouncer active connections drop below 45/100 and waiting queue remains 0 for 5 minutes.",
          "checkout-api HTTP 503 rate falls to 0.00% and p99 latency returns below 120ms.",
          "Zero idle-in-transaction sessions older than 15s in pg_stat_activity."
        ]
      }
    },
    gpu_oom: {
      badge: "K8s GPU + VRAM Telemetry",
      caption: "NVIDIA H100 80GB inference pod VRAM saturation & KV-cache OOMKill trace.",
      rawLogs: [
        "2026-12-23T18:04:10.021Z INFO  [vllm-worker-03] gpu=H100-80GB vram_used=61.4GB kv_cache_util=72% latency=185ms status=200",
        "2026-12-23T18:05:19.440Z WARN  [vllm-worker-03] batch_size=64 long_prompt_tokens=98400 kv_cache_util=96% latency=1420ms",
        "2026-12-23T18:05:24.112Z ERROR [vllm-worker-03] RuntimeError: CUDA out of memory. Tried to allocate 2.40 GiB (GPU 0; 79.15 GiB total, 78.92 GiB allocated) duration=3950ms status=503",
        "2026-12-23T18:05:24.889Z FATAL [kubelet] pod=llm-infer-03 container=vllm OOMKilled exit code 137 (CrashLoopBackOff)",
        "2026-12-23T18:05:26.014Z ERROR [gateway] Authorization: Bearer sk-nebius-demo-99887766554433221100 upstream timed out duration=5100ms status=504",
        "2026-12-23T18:05:27.770Z ERROR [gateway] api_key=nb_live_a8f9c2d1e4b6093a4c11223344 status=503 latency=4900ms"
      ].join("\n"),
      chart: {
        title: "vllm-worker-03 · Request p99 Latency (ms) vs H100 VRAM Utilization (%)",
        seriesA: [160, 175, 185, 240, 510, 1420, 2900, 3950, 5100, 4900, 4800, 4700],
        seriesB: [62, 66, 72, 79, 88, 96, 99, 100, 100, 99, 100, 100],
        callouts: [
          { x: 430, y: 112, w: 205, h: 58, label: "H100 VRAM hits 99.7% (78.9 GiB)" },
          { x: 645, y: 68, w: 205, h: 60, label: "OOMKilled (exit 137) -> 503/504" }
        ]
      },
      walkthroughRca: {
        incident_title: "H100 Inference Pod CUDA OOMKill Driven by Unbounded 98k-Token Batch KV-Cache",
        severity: "SEV-1",
        confidence: 0.95,
        executive_summary: "A concurrent batch of 64 requests containing a 98,400-token prompt pushed vllm-worker-03 KV-cache usage from 72% to 99.7% (78.92/79.15 GiB), triggering a 2.40 GiB CUDA allocation failure and kubelet OOMKilled (exit code 137).",
        visual_log_correlations: [
          {
            visual_cue: "VRAM utilization climbs monotonically from 72% to 100% between ticks 3-8.",
            log_evidence: "18:05:19.440Z WARN batch_size=64 long_prompt_tokens=98400 kv_cache_util=96%",
            inference: "Long-context prefill + high concurrency exhausted contiguous VRAM headroom before eviction could run."
          },
          {
            visual_cue: "Latency jumps to 5,100ms right as VRAM pins at ceiling.",
            log_evidence: "18:05:24.889Z FATAL pod=llm-infer-03 container=vllm OOMKilled exit code 137 (CrashLoopBackOff)",
            inference: "In-flight requests stalled until the gateway 5s timeout fired while the container entered CrashLoopBackOff."
          }
        ],
        root_cause_chain: [
          "No max_num_batched_tokens cap prevented a 98.4k-token prompt from scheduling alongside 63 active requests.",
          "KV-cache consumed 78.92 GiB of 79.15 GiB on GPU 0, leaving <250 MiB free.",
          "The next 2.40 GiB PyTorch allocator call raised CUDA OOM and kubelet terminated the pod with exit code 137."
        ],
        remediation_steps: [
          {
            priority: "IMMEDIATE",
            action: "Lower gpu_memory_utilization to 0.85 and cap max_num_batched_tokens to 32768.",
            command: "kubectl set env deployment/llm-infer GPU_MEMORY_UTILIZATION=0.85 MAX_NUM_BATCHED_TOKENS=32768 -n ml-prod",
            expected_effect: "Preserves ~12 GiB VRAM safety buffer and prevents CrashLoopBackOff under long-context bursts."
          },
          {
            priority: "SHORT_TERM",
            action: "Enable chunked prefill and route >64k-token prompts to dedicated long-context replicas.",
            command: "kubectl patch deployment/llm-infer -n ml-prod --type=json -p='[{\"op\":\"add\",\"path\":\"/spec/template/spec/containers/0/args/-\",\"value\":\"--enable-chunked-prefill\"}]'",
            expected_effect: "Eliminates prefill memory spikes without sacrificing throughput."
          }
        ],
        verification_checks: [
          "Pod restart count on llm-infer-03 stays at 0 across 15 minutes of load.",
          "Peak H100 VRAM utilization remains <= 86% during 100k-token stress test."
        ]
      }
    },
    auth_skew: {
      badge: "Edge Gateway 401 Heatmap",
      caption: "API Gateway regional 401 spike correlated with NTP clock skew on edge-ap-02.",
      rawLogs: [
        "2026-12-23T09:10:01.012Z INFO  [edge-ap-02] jwt_verify ok user=ops@company.io latency=14ms status=200",
        "2026-12-23T09:11:08.501Z WARN  [chronyd] System clock stepped backward by 47.3s on node edge-ap-02 (drift_exceeded)",
        "2026-12-23T09:11:09.110Z ERROR [edge-ap-02] jwt token not yet valid (nbf > now by 46s) status=401 latency=19ms",
        "2026-12-23T09:11:10.334Z ERROR [edge-ap-02] jwt token not yet valid (nbf > now by 45s) status=401 latency=22ms",
        "2026-12-23T09:11:12.905Z ERROR [edge-ap-02] 401 unauthorized burst rate=38% on /v1/auth/verify latency=31ms status=401"
      ].join("\n"),
      chart: {
        title: "edge-ap-02 · Auth Verify Latency (ms) vs 401 Rejection Rate (%)",
        seriesA: [12, 14, 15, 14, 18, 19, 22, 31, 29, 27, 25, 24],
        seriesB: [0, 0, 0, 1, 2, 34, 38, 41, 39, 37, 38, 36],
        callouts: [
          { x: 390, y: 150, w: 220, h: 56, label: "401 jumps 0% -> 41% after NTP step" },
          { x: 640, y: 265, w: 200, h: 54, label: "Latency stays flat (~25ms): fast reject" }
        ]
      },
      walkthroughRca: {
        incident_title: "Regional 401 Auth Surge Caused by -47.3s NTP Clock Skew on edge-ap-02",
        severity: "SEV-2",
        confidence: 0.98,
        executive_summary: "At 09:11:08Z, chronyd stepped edge-ap-02 backward by 47.3 seconds, causing freshly minted JWTs (nbf = current UTC) to be rejected with HTTP 401 at 38-41% while latency stayed flat at ~25ms.",
        visual_log_correlations: [
          {
            visual_cue: "401 rejection rate steps abruptly from 0% to 41% while latency remains flat at ~25ms.",
            log_evidence: "09:11:09.110Z ERROR jwt token not yet valid (nbf > now by 46s) status=401",
            inference: "Fast local rejection with zero latency spike rules out upstream IdP outage and points directly to local clock validation."
          }
        ],
        root_cause_chain: [
          "VM host pause caused a -47.3s clock discrepancy on edge-ap-02.",
          "JWT middleware enforced strict nbf validation with 0s leeway.",
          "All tokens minted within the last 47 seconds failed verification locally with HTTP 401."
        ],
        remediation_steps: [
          {
            priority: "IMMEDIATE",
            action: "Force immediate chrony makestep sync on edge-ap-02 and verify stratum offset < 5ms.",
            command: "ssh edge-ap-02 'sudo chronyc -a makestep && chronyc tracking'",
            expected_effect: "Eliminates the 47s nbf skew immediately and restores 200 responses."
          },
          {
            priority: "PREVENTIVE",
            action: "Configure 15s JWT nbf/iat leeway and alert when node clock drift exceeds 500ms.",
            command: "kubectl set env deployment/edge-gateway JWT_CLOCK_LEEWAY_SEC=15 -n edge",
            expected_effect: "Prevents transient hypervisor jitter from triggering customer 401s."
          }
        ],
        verification_checks: [
          "chronyc tracking reports System time offset < 0.010 seconds.",
          "HTTP 401 rate on /v1/auth/verify returns below 0.2%."
        ]
      }
    }
  };

  const REDACTION_RULES = [
    ["PEM_PRIVATE_KEY", /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g, "[REDACTED:PEM_PRIVATE_KEY]"],
    ["AWS_ACCESS_KEY", /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g, "[REDACTED:AWS_ACCESS_KEY]"],
    ["JWT_TOKEN", /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g, "[REDACTED:JWT_TOKEN]"],
    ["BEARER_TOKEN", /(Authorization\s*[:=]\s*Bearer\s+)([A-Za-z0-9._~+/-]{12,}=*)/gi, "$1[REDACTED:BEARER_TOKEN]"],
    ["GENERIC_API_KEY", /\b((?:api[_-]?key|secret[_-]?key|nebius[_-]?api[_-]?key|token|password)\s*[:=]\s*["']?)([A-Za-z0-9_\-.]{12,})(["']?)/gi, "$1[REDACTED:SECRET]$3"],
    ["DB_CONNECTION_CRED", /((?:postgres|postgresql|mysql|redis|mongodb(?:\+srv)?):\/\/[^:\s\/]+:)([^@\s\/]+)(@)/g, "$1[REDACTED:DB_PASS]$3"],
    ["EMAIL_ADDRESS", /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, "[REDACTED:EMAIL]"]
  ];

  const SIGNATURES = [
    ["DB_POOL_EXHAUSTED", /connection pool|too many connections|timeout acquiring connection|pgbouncer|max_connections/i],
    ["CUDA_OOM", /CUDA out of memory|OOMKilled|exit code 137|kv_cache/i],
    ["AUTH_CLOCK_SKEW", /jwt.*(?:expired|not yet valid|nbf)|clock skew|401 unauthorized/i],
    ["UPSTREAM_503", /503 Service Unavailable|504 Gateway Timeout|upstream timed out|circuit breaker open/i]
  ];

  let currentScenarioKey = "checkout_503";
  let rawLogsText = SCENARIOS[currentScenarioKey].rawLogs;
  let showSanitized = true;
  let showAnnotations = true;
  let uploadedImage = null;
  let lastRcaData = null;
  const el = (id) => document.getElementById(id);

  function redactLogs(text) {
    let out = text;
    let total = 0;
    for (const rule of REDACTION_RULES) {
      const m = out.match(rule[1]);
      if (m) total += m.length;
      out = out.replace(rule[1], rule[2]);
    }
    return { sanitized: out, total: total };
  }

  function percentile(sorted, p) {
    if (!sorted.length) return null;
    if (sorted.length === 1) return sorted[0];
    const rank = (p / 100) * (sorted.length - 1);
    const lo = Math.floor(rank), hi = Math.ceil(rank);
    return lo === hi ? sorted[lo] : sorted[lo] + (rank - lo) * (sorted[hi] - sorted[lo]);
  }

  function analyzePreflight(sanitized) {
    const lines = sanitized.split(/\r?\n/).filter((l) => l.trim().length > 0);
    let errLines = 0, http5xx = 0;
    const lats = [];
    for (const ln of lines) {
      if (/\b(FATAL|CRITICAL|ERROR|ERR|OOMKilled|CrashLoopBackOff)\b/i.test(ln)) errLines++;
      const stMatches = Array.from(ln.matchAll(/\b(?:status[=:\s]+|HTTP\/\d\.\d\s+)([45]\d{2})\b/g));
      for (const m of stMatches) { if (m[1].startsWith("5")) http5xx++; }
      const latMatches = Array.from(ln.matchAll(/(?:latency|duration|elapsed|p99|p95|took)[=_:\s]+(\d+(?:\.\d+)?)\s*(ms|s)\b/gi));
      for (const m of latMatches) {
        let v = parseFloat(m[1]);
        if (m[2].toLowerCase() === "s") v *= 1000;
        lats.push(v);
      }
    }
    lats.sort((a, b) => a - b);
    const sigs = SIGNATURES.filter((s) => s[1].test(sanitized)).map((s) => s[0]);
    const inputTokens = Math.ceil(sanitized.length / 4) + 480 + 1024;
    const outputTokens = 1200;
    const cost = (inputTokens / 1e6) * 0.30 + (outputTokens / 1e6) * 0.90;
    const cachedCost = (inputTokens / 1e6) * 0.06 + (outputTokens / 1e6) * 0.90;
    return {
      totalLines: lines.length, errLines: errLines, http5xx: http5xx,
      p95: percentile(lats, 95), p99: percentile(lats, 99),
      maxLat: lats.length ? lats[lats.length - 1] : null,
      sigs: sigs, inputTokens: inputTokens, outputTokens: outputTokens,
      ctxPct: (inputTokens / 1e6) * 100, cost: cost, cachedCost: cachedCost
    };
  }

  function drawScenarioCanvas() {
    const canvas = el("evidenceCanvas");
    const ctx = canvas.getContext("2d");
    const W = canvas.width, H = canvas.height;
    ctx.clearRect(0, 0, W, H);
    if (uploadedImage) {
      const scale = Math.min(W / uploadedImage.width, H / uploadedImage.height);
      const dw = uploadedImage.width * scale, dh = uploadedImage.height * scale;
      ctx.fillStyle = "#060b14"; ctx.fillRect(0, 0, W, H);
      ctx.drawImage(uploadedImage, (W - dw) / 2, (H - dh) / 2, dw, dh);
      el("imageSizeInfo").textContent = uploadedImage.width + "x" + uploadedImage.height + " Custom";
      return;
    }
    const ch = SCENARIOS[currentScenarioKey].chart;
    ctx.fillStyle = "#070d18"; ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = "#0e172a"; ctx.fillRect(0, 0, W, 44);
    ctx.strokeStyle = "#1f2e4a"; ctx.beginPath(); ctx.moveTo(0, 44); ctx.lineTo(W, 44); ctx.stroke();
    ctx.fillStyle = "#e2e8f0"; ctx.font = "600 14px Inter, sans-serif"; ctx.fillText(ch.title, 18, 27);
    ctx.fillStyle = "#38bdf8"; ctx.fillRect(W - 285, 17, 12, 10);
    ctx.fillStyle = "#94a3b8"; ctx.font = "12px monospace"; ctx.fillText("Latency (ms)", W - 267, 26);
    ctx.fillStyle = "#f59e0b"; ctx.fillRect(W - 150, 17, 12, 10);
    ctx.fillStyle = "#94a3b8"; ctx.fillText("Util / Err (%)", W - 132, 26);
    const pad = { l: 64, r: 54, t: 70, b: 56 };
    const pw = W - pad.l - pad.r, ph = H - pad.t - pad.b;
    ctx.strokeStyle = "#162238"; ctx.lineWidth = 1;
    const maxA = Math.max.apply(null, ch.seriesA.concat([100]));
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ph * i) / 4;
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.fillStyle = "#64748b"; ctx.font = "11px monospace";
      ctx.fillText((100 - i * 25) + "%", W - pad.r + 8, y + 4);
      ctx.fillText(Math.round(maxA * (1 - i / 4)) + "ms", 10, y + 4);
    }
    ctx.strokeStyle = "#f59e0b"; ctx.lineWidth = 2.6; ctx.beginPath();
    ch.seriesB.forEach((v, i) => {
      const x = pad.l + (pw * i) / (ch.seriesB.length - 1), y = pad.t + ph * (1 - v / 100);
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.strokeStyle = "#38bdf8"; ctx.lineWidth = 3; ctx.beginPath();
    ch.seriesA.forEach((v, i) => {
      const x = pad.l + (pw * i) / (ch.seriesA.length - 1), y = pad.t + ph * (1 - v / maxA);
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
    });
    ctx.stroke();
    ch.seriesA.forEach((v, i) => {
      const x = pad.l + (pw * i) / (ch.seriesA.length - 1), y = pad.t + ph * (1 - v / maxA);
      ctx.fillStyle = v > maxA * 0.65 ? "#f43f5e" : "#38bdf8";
      ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#64748b"; ctx.font = "11px monospace"; ctx.fillText("t+" + (i * 15) + "s", x - 16, H - 22);
    });
    if (showAnnotations) {
      for (const c of ch.callouts) {
        ctx.fillStyle = "rgba(244, 63, 94, 0.14)"; ctx.strokeStyle = "#f43f5e"; ctx.lineWidth = 1.5;
        ctx.fillRect(c.x, c.y, c.w, c.h); ctx.strokeRect(c.x, c.y, c.w, c.h);
        ctx.fillStyle = "#ffe4e6"; ctx.font = "600 11px Inter, sans-serif"; ctx.fillText(c.label, c.x + 8, c.y + 22);
        ctx.fillStyle = "#fda4af"; ctx.font = "10px monospace"; ctx.fillText("Nemotron VL anchor", c.x + 8, c.y + 42);
      }
    }
    el("imageSizeInfo").textContent = "900x460 PNG";
  }

  function buildNebiusPayload(sanitized, pre, includeImageData) {
    const dataUri = includeImageData ? el("evidenceCanvas").toDataURL("image/png") : "data:image/png;base64,<BASE64_SCREENSHOT_OMITTED_FOR_PREVIEW>";
    return {
      model: MODEL_ID,
      messages: [
        { role: "system", content: "You are TraceLens running on NVIDIA Nemotron 3.5 Super VL via Nebius Token Factory. Cross-reference visual dashboard evidence with sanitized production logs and return a structured JSON RCA." },
        {
          role: "user",
          content: [
            { type: "text", text: "PRE-FLIGHT TELEMETRY: errors=" + pre.errLines + "/" + pre.totalLines + ", http5xx=" + pre.http5xx + ", p99=" + (pre.p99 || "n/a") + "ms, signatures=[" + pre.sigs.join(", ") + "]\n\nSANITIZED LOGS:\n" + sanitized },
            { type: "image_url", image_url: { url: dataUri } }
          ]
        }
      ],
      temperature: 0.15, max_tokens: 1600, store: false,
      tools: [
        { type: "function", function: { name: "query_log_slice", description: "Search sanitized logs for keyword", parameters: { type: "object", properties: { keyword: { type: "string" } }, required: ["keyword"] } } },
        { type: "function", function: { name: "check_runbook_rule", description: "Fetch SRE guardrail for detected signature", parameters: { type: "object", properties: { signature: { type: "string" } }, required: ["signature"] } } },
        { type: "function", function: { name: "estimate_blast_radius", description: "Classify severity tier from 5xx count and p99", parameters: { type: "object", properties: { http_5xx_count: { type: "integer" }, p99_ms: { type: "number" } }, required: ["http_5xx_count", "p99_ms"] } } }
      ],
      tool_choice: "auto"
    };
  }

  function refreshAll() {
    const red = redactLogs(rawLogsText);
    const pre = analyzePreflight(red.sanitized);
    el("logInput").value = showSanitized ? red.sanitized : rawLogsText;
    el("redactionBadge").textContent = red.total + " secret" + (red.total === 1 ? "" : "s") + " scrubbed locally";
    el("kpiErrors").textContent = pre.errLines + " / " + pre.totalLines;
    el("kpiHttp").textContent = "HTTP 5xx: " + pre.http5xx;
    el("kpiLatency").textContent = pre.p95 !== null ? Math.round(pre.p95) + " / " + Math.round(pre.p99) + " ms" : "n/a";
    el("kpiMaxLat").textContent = pre.maxLat !== null ? "Max: " + Math.round(pre.maxLat) + " ms" : "Max: --";
    el("kpiTokens").textContent = pre.inputTokens.toLocaleString();
    el("kpiCtxPct").textContent = pre.ctxPct.toFixed(3) + "% of 1M ctx";
    el("kpiCost").textContent = "$" + pre.cost.toFixed(5);
    el("kpiCachedCost").textContent = "Cached: $" + pre.cachedCost.toFixed(5);
    el("ctxLabel").textContent = pre.inputTokens.toLocaleString() + " / 1,000,000";
    el("ctxBarFill").style.width = Math.max(1.5, Math.min(100, pre.ctxPct * 12)) + "%";
    el("signaturePills").innerHTML = pre.sigs.length ? pre.sigs.map((s) => '<span class="badge sev2">' + s + "</span>").join("") : '<span class="badge info">NO KNOWN SIGNATURE</span>';
    el("payloadPreview").textContent = JSON.stringify(buildNebiusPayload(red.sanitized, pre, false), null, 2);
    return { red: red, pre: pre };
  }

  function renderRca(rca, toolTrace) {
    lastRcaData = { rca: rca, toolTrace: toolTrace };
    el("rcaSeverity").textContent = rca.severity || "SEV-2";
    el("rcaSeverity").className = "badge " + (rca.severity === "SEV-1" ? "sev1" : "sev2");
    el("rcaTitle").textContent = rca.incident_title || "Incident Root-Cause Analysis";
    el("rcaConfidence").textContent = "Confidence: " + Math.round((rca.confidence || 0.9) * 100) + "%";
    el("rcaSummary").textContent = rca.executive_summary || "";
    el("corrBody").innerHTML = (rca.visual_log_correlations || []).map((c) => "<tr><td>" + c.visual_cue + "</td><td><code>" + c.log_evidence + "</code></td><td>" + c.inference + "</td></tr>").join("");
    el("causalChain").innerHTML = (rca.root_cause_chain || []).map((s) => '<li style="margin-bottom:6px;">' + s + "</li>").join("");
    el("toolTraceContainer").innerHTML = (toolTrace || []).map((t, i) => '<div class="step-card"><div style="display:flex;justify-content:space-between;align-items:center;"><strong>#' + (i + 1) + " · <code>" + t.name + '</code></strong><span class="badge ok">executed locally</span></div><pre>' + JSON.stringify({ arguments: t.arguments, result: t.result }, null, 2) + "</pre></div>").join("");
    el("runbookContainer").innerHTML = (rca.remediation_steps || []).map((st, idx) => '<div class="step-card"><div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;"><div><span class="badge ' + (st.priority === "IMMEDIATE" ? "sev1" : "info") + '">' + st.priority + "</span> <strong>" + st.action + '</strong></div><button class="sm" data-copy-cmd="' + idx + '">Copy Command</button></div><pre>' + st.command + '</pre><div style="font-size:12px;color:var(--muted);margin-top:6px;">Expected effect: ' + st.expected_effect + "</div></div>").join("");
    document.querySelectorAll("[data-copy-cmd]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = parseInt(btn.getAttribute("data-copy-cmd"), 10);
        if (navigator.clipboard) navigator.clipboard.writeText(rca.remediation_steps[idx].command);
        btn.textContent = "Copied!";
        setTimeout(() => { btn.textContent = "Copy Command"; }, 1200);
      });
    });
    el("verifyList").innerHTML = (rca.verification_checks || []).map((v) => '<li style="margin-bottom:5px;">' + v + "</li>").join("");
  }

  function runWalkthrough() {
    const res = refreshAll();
    const sc = SCENARIOS[currentScenarioKey];
    const sig = res.pre.sigs[0] || "UPSTREAM_503";
    const matches = res.red.sanitized.split("\n").filter((l) => /ERROR|FATAL/i.test(l)).slice(0, 3);
    const trace = [
      { name: "query_log_slice", arguments: { keyword: "ERROR", max_lines: 3 }, result: { match_count: matches.length, matches: matches } },
      { name: "check_runbook_rule", arguments: { signature: sig }, result: { signature: sig, status: "MATCHED_SRE_GUARDRAIL" } },
      { name: "estimate_blast_radius", arguments: { http_5xx_count: res.pre.http5xx, p99_ms: Math.round(res.pre.p99 || 0) }, result: { recommended_severity: sc.walkthroughRca.severity } }
    ];
    el("runStatus").textContent = "Walkthrough Complete (Nemotron 3.5 Super VL Schema)";
    el("runStatus").className = "badge ok";
    renderRca(sc.walkthroughRca, trace);
  }

  async function runLive() {
    const mode = el("modeSelect").value;
    if (mode === "walkthrough") { runWalkthrough(); return; }
    const res = refreshAll();
    const apiKey = el("apiKeyInput").value.trim();
    el("runStatus").textContent = "Calling Nebius Token Factory...";
    el("runStatus").className = "badge info";
    try {
      if (mode === "live_local") {
        const resp = await fetch("/api/analyze", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ logs: rawLogsText, api_key: apiKey || undefined, model: MODEL_ID, image_data_uri: el("evidenceCanvas").toDataURL("image/png") })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
        el("runStatus").textContent = "Live Nebius OK (" + MODEL_ID + ")";
        el("runStatus").className = "badge ok";
        renderRca(data.result.rca, data.result.tool_trace || []);
        return;
      }
      if (!apiKey) throw new Error("Enter a NEBIUS_API_KEY for direct browser calls, or switch to Interactive Walkthrough.");
      const payload = buildNebiusPayload(res.red.sanitized, res.pre, true);
      delete payload.tools; delete payload.tool_choice;
      const resp = await fetch(NEBIUS_ENDPOINT, {
        method: "POST",
        headers: { "Authorization": "Bearer " + apiKey, "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error((data.error && data.error.message) || JSON.stringify(data).slice(0, 220));
      const content = (data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content) || "";
      let parsed;
      try { parsed = JSON.parse(content); } catch (_e) {
        parsed = { incident_title: "Nemotron 3.5 Super VL Analysis", severity: "SEV-2", confidence: 0.9, executive_summary: content, visual_log_correlations: [], root_cause_chain: [], remediation_steps: [], verification_checks: [] };
      }
      el("runStatus").textContent = "Live Nebius OK (" + MODEL_ID + ")";
      el("runStatus").className = "badge ok";
      renderRca(parsed, []);
    } catch (err) {
      el("runStatus").textContent = "API Error: " + err.message;
      el("runStatus").className = "badge sev1";
    }
  }

  document.querySelectorAll("[data-scenario]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-scenario]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentScenarioKey = btn.getAttribute("data-scenario");
      uploadedImage = null;
      rawLogsText = SCENARIOS[currentScenarioKey].rawLogs;
      el("visualBadge").textContent = SCENARIOS[currentScenarioKey].badge;
      el("visualCaption").textContent = SCENARIOS[currentScenarioKey].caption;
      drawScenarioCanvas();
      runWalkthrough();
    });
  });

  el("toggleAnnotations").addEventListener("click", () => {
    showAnnotations = !showAnnotations;
    el("toggleAnnotations").classList.toggle("active", showAnnotations);
    el("toggleAnnotations").textContent = "Visual Callouts: " + (showAnnotations ? "ON" : "OFF");
    drawScenarioCanvas();
  });

  el("toggleSanitized").addEventListener("click", () => {
    showSanitized = !showSanitized;
    el("toggleSanitized").classList.toggle("active", showSanitized);
    el("toggleSanitized").textContent = "View: " + (showSanitized ? "Sanitized" : "Raw (Unredacted)");
    refreshAll();
  });

  el("logInput").addEventListener("input", (e) => {
    rawLogsText = e.target.value;
    showSanitized = false;
    el("toggleSanitized").classList.remove("active");
    el("toggleSanitized").textContent = "View: Raw (Editing)";
    refreshAll();
  });

  el("imageUpload").addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        uploadedImage = img;
        el("visualBadge").textContent = file.name;
        el("visualCaption").textContent = "Custom uploaded screenshot encoded as base64 data URI for Nemotron 3.5 Super VL.";
        drawScenarioCanvas();
        refreshAll();
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });

  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-tab]").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      el(btn.getAttribute("data-tab")).classList.add("active");
    });
  });

  el("runRcaBtn").addEventListener("click", runLive);
  el("copyCurlBtn").addEventListener("click", () => {
    const curl = [
      "curl --request POST \\",
      "  --url " + NEBIUS_ENDPOINT + " \\",
      "  --header \"Authorization: Bearer $NEBIUS_API_KEY\" \\",
      "  --header \"Content-Type: application/json\" \\",
      "  --data '" + el("payloadPreview").textContent.replace(/'/g, "'\\''") + "'"
    ].join("\n");
    if (navigator.clipboard) navigator.clipboard.writeText(curl);
    el("copyCurlBtn").textContent = "Copied curl!";
    setTimeout(() => { el("copyCurlBtn").textContent = "Copy curl Command"; }, 1400);
  });

  el("exportMdBtn").addEventListener("click", () => {
    if (!lastRcaData) return;
    const r = lastRcaData.rca;
    const lines = [
      "# Incident Postmortem: " + r.incident_title,
      "", "- **Severity**: " + r.severity,
      "- **Confidence**: " + Math.round((r.confidence || 0.9) * 100) + "%",
      "- **Model**: " + MODEL_ID + " via Nebius Token Factory",
      "", "## Executive Summary", r.executive_summary,
      "", "## Root-Cause Chain"
    ];
    (r.root_cause_chain || []).forEach((s, i) => lines.push((i + 1) + ". " + s));
    lines.push("", "## Remediation Runbook");
    (r.remediation_steps || []).forEach((st) => lines.push("- **[" + st.priority + "]** " + st.action + "\n  " + st.command));
    const blob = new Blob([lines.join("\n")], { type: "text/markdown" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "tracelens-postmortem-" + currentScenarioKey + ".md";
    a.click();
  });

  drawScenarioCanvas();
  runWalkthrough();
})();
