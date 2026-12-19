/* kro. DBMS Live Ops Monitor — Real-Data Blueprint Client (100% Offline, Zero Fake Pulses) */
(() => {
  "use strict";

  const POLL_MS = 2000;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const state = {
    paused: false,
    timerId: null,
    seenWireEventIds: new Set(),
  };

  const $ = (id) => document.getElementById(id);

  function esc(v) {
    return String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtNum(v, decimals = 0) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return Number(v).toLocaleString(undefined, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  function fmtBytes(b) {
    if (b === null || b === undefined) return "--";
    const n = Number(b);
    if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(2)} MB`;
    if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${n} B`;
  }

  function isDownStatus(st) {
    const s = String(st || "").trim().toUpperCase();
    return (
      s === "OFFLINE" ||
      s === "ERROR" ||
      s === "TIMEOUT" ||
      s === "UNSAFE_CONFIG" ||
      s.startsWith("DOWN") ||
      s.startsWith("MAINT") ||
      s.startsWith("DRAIN") ||
      s.startsWith("NOLB")
    );
  }

  function humanStatus(st) {
    const s = String(st || "").trim();
    const low = s.toLowerCase();
    if (!low || low === "not_configured") return "Not connected";
    if (low === "online" || low === "up") return "UP";
    if (low === "offline" || low === "down") return "DOWN";
    if (isDownStatus(s)) return s.toUpperCase();
    return low.replaceAll("_", " ");
  }

  function statusBadgeClass(st) {
    const s = String(st || "").toLowerCase();
    if (s === "online" || s === "up" || s === "open" || s === "streaming") return "badge-up";
    if (isDownStatus(st)) return "badge-down";
    return "badge-muted";
  }

  function dotColor(st) {
    const s = String(st || "").toLowerCase();
    if (s === "online" || s === "up" || s === "open") return "#137347";
    if (isDownStatus(st)) return "#c0281c";
    return "#94a3b8";
  }

  function buildPolyline(vals, x0, x1, yTop, yBot, maxVal) {
    const step = (x1 - x0) / Math.max(1, vals.length - 1);
    return vals.map((v, i) => {
      const x = x0 + i * step;
      const clamped = Math.max(0, Math.min(maxVal, v));
      const y = yBot - (clamped / maxVal) * (yBot - yTop);
      return [x, y];
    });
  }

  function renderMiniSpark(svgId, rawVals, stroke, fill) {
    const svg = $(svgId);
    if (!svg) return;
    const vals = rawVals.filter((v) => v !== null && v !== undefined && !Number.isNaN(Number(v))).map(Number);
    if (vals.length < 2) {
      svg.innerHTML = `<line x1="2" y1="19" x2="138" y2="19" stroke="#d6e0f2" stroke-dasharray="3 3" stroke-width="1.2"/>`;
      return;
    }
    const maxV = Math.max(...vals, 1) * 1.15;
    const pts = buildPolyline(vals.slice(-20), 2, 138, 3, 21, maxV);
    const dLine = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
    const dArea = `${dLine} L 138 23 L 2 23 Z`;
    svg.innerHTML =
      `<path d="${dArea}" fill="${fill}"/>` +
      `<path d="${dLine}" fill="none" stroke="${stroke}" stroke-width="1.8"/>`;
  }

  function renderCpuHistogram(cpuVals) {
    const host = $("cpu-hist");
    if (!host) return;
    const clean = cpuVals.filter((v) => v !== null && v !== undefined).map(Number).slice(-20);
    const bars = [];
    for (let i = 0; i < 20; i++) {
      const v = clean[clean.length - 20 + i];
      if (v === undefined) {
        bars.push(`<span style="height:18%"></span>`);
      } else {
        const h = Math.max(14, Math.min(100, Math.round(v)));
        const cls = v >= 75 ? "hot" : v >= 40 ? "hi" : "";
        bars.push(`<span class="${cls}" style="height:${h}%"></span>`);
      }
    }
    host.innerHTML = bars.join("");
  }

  function renderLatGraph(history) {
    const svg = $("lat-graph");
    if (!svg) return;
    const vals = history.map((h) => h.latency_ms).filter((v) => v !== null && v !== undefined).map(Number);
    if (vals.length < 2) {
      svg.innerHTML =
        `<line x1="38" y1="96" x2="318" y2="96" stroke="#cbd7ee" stroke-width="1"/>` +
        `<text x="178" y="56" text-anchor="middle" fill="#667799" font-size="10" font-family="IBM Plex Mono, monospace">Waiting for query latency samples...</text>`;
      return;
    }
    const recent = vals.slice(-30);
    const maxVal = Math.max(...recent, 10) * 1.15;
    const pts = buildPolyline(recent, 38, 318, 12, 96, maxVal);
    const dLine = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
    const dArea = `${dLine} L 318 96 L 38 96 Z`;
    const last = pts[pts.length - 1];
    const isSlow = recent[recent.length - 1] >= 100;
    const strokeCol = isSlow ? "#c0281c" : "#2349bf";
    const fillCol = isSlow ? "rgba(192,40,28,0.12)" : "rgba(35,73,191,0.12)";
    const fmtY = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)}s` : `${Math.round(n)}ms`);

    svg.innerHTML =
      `<line x1="38" y1="12" x2="318" y2="12" stroke="#e2eaf8" stroke-width="1"/>` +
      `<line x1="38" y1="54" x2="318" y2="54" stroke="#e2eaf8" stroke-width="1"/>` +
      `<line x1="38" y1="96" x2="318" y2="96" stroke="#cbd7ee" stroke-width="1"/>` +
      `<text x="33" y="16" text-anchor="end" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">${fmtY(maxVal)}</text>` +
      `<text x="33" y="57" text-anchor="end" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">${fmtY(maxVal / 2)}</text>` +
      `<text x="33" y="99" text-anchor="end" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">0ms</text>` +
      `<text x="38" y="112" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">-${recent.length * 2}s</text>` +
      `<text x="318" y="112" text-anchor="end" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">now</text>` +
      `<path d="${dArea}" fill="${fillCol}"/>` +
      `<path d="${dLine}" fill="none" stroke="${strokeCol}" stroke-width="2"/>` +
      `<circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="3.5" fill="${strokeCol}" stroke="#fff" stroke-width="1.5"/>`;
  }

  function renderCpuGraph(history) {
    const svg = $("cpu-graph");
    if (!svg) return;
    const pri = history.map((h) => h.primary_cpu_pct).filter((v) => v !== null && v !== undefined).map(Number).slice(-30);
    const repA = history.map((h) => h.replica_a_cpu_pct).filter((v) => v !== null && v !== undefined).map(Number).slice(-30);
    const repB = history.map((h) => h.replica_b_cpu_pct).filter((v) => v !== null && v !== undefined).map(Number).slice(-30);

    let inner =
      `<line x1="34" y1="10" x2="318" y2="10" stroke="#e2eaf8" stroke-width="1"/>` +
      `<line x1="34" y1="46" x2="318" y2="46" stroke="#e2eaf8" stroke-width="1"/>` +
      `<line x1="34" y1="82" x2="318" y2="82" stroke="#cbd7ee" stroke-width="1"/>` +
      `<text x="29" y="14" text-anchor="end" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">100%</text>` +
      `<text x="29" y="49" text-anchor="end" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">50%</text>` +
      `<text x="29" y="85" text-anchor="end" fill="#667799" font-size="8.5" font-family="IBM Plex Mono, monospace">0%</text>`;

    const series = [
      [pri, "#c0281c"],
      [repA, "#2349bf"],
      [repB, "#137347"],
    ];
    let drew = false;
    for (const [vals, col] of series) {
      if (vals.length < 2) continue;
      drew = true;
      const pts = buildPolyline(vals, 34, 318, 10, 82, 100);
      const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
      const last = pts[pts.length - 1];
      inner += `<path d="${d}" fill="none" stroke="${col}" stroke-width="2"/>`;
      inner += `<circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="3" fill="${col}" stroke="#fff" stroke-width="1.2"/>`;
    }
    if (!drew) {
      inner += `<text x="176" y="49" text-anchor="middle" fill="#667799" font-size="9.5" font-family="IBM Plex Mono, monospace">Not connected — run node_agent.py on DB laptops</text>`;
    }
    svg.innerHTML = inner;
  }

  /* Real-delta-only SVG packet pulse animation (zero fake pulses) */
  function fireWirePulse(event) {
    if (REDUCED_MOTION) return;
    const layer = $("packet-layer");
    if (!layer) return;

    let pathId = "wire-write-primary";
    let color = "#c0281c";
    if (event.kind === "wal") {
      pathId = event.target === "replica_b" ? "wire-wal-replica-b" : "wire-wal-replica-a";
      color = "#137347";
    } else if (event.kind === "read") {
      pathId = event.target === "replica_b" ? "wire-read-replica-b" : "wire-read-replica-a";
      color = "#2349bf";
    }
    const path = $(pathId);
    if (!path || typeof path.getTotalLength !== "function") return;

    const totalLen = path.getTotalLength();
    const circle = document.createElementNS(SVG_NS, "circle");
    circle.setAttribute("r", "5");
    circle.setAttribute("fill", color);
    circle.setAttribute("stroke", "#ffffff");
    circle.setAttribute("stroke-width", "1.8");
    layer.appendChild(circle);

    const start = performance.now();
    const dur = 750;
    function step(now) {
      const t = Math.min(1, (now - start) / dur);
      const pt = path.getPointAtLength(t * totalLen);
      circle.setAttribute("transform", `translate(${pt.x.toFixed(1)},${pt.y.toFixed(1)})`);
      if (t < 1) requestAnimationFrame(step);
      else circle.remove();
    }
    requestAnimationFrame(step);
  }

  function isReplicaBName(name) {
    const low = String(name || "").trim().toLowerCase();
    return (
      low.includes("replica_b") ||
      low.includes("replica-b") ||
      low.includes("replicab") ||
      low.includes("rei") ||
      /(?:^|[_\-\s])b$/.test(low)
    );
  }

  function renderSnapshot(snap) {
    const pollMs = Math.max(500, Number(snap.poll_interval_seconds || POLL_MS / 1000) * 1000);
    const snapTsMs = snap.timestamp_utc ? Date.parse(snap.timestamp_utc) : Number.NaN;
    const ageMs = Number.isNaN(snapTsMs) ? 0 : Date.now() - snapTsMs;
    const isStale = ageMs > 3 * pollMs || Boolean(snap.collector_error);
    const dt = Number.isNaN(snapTsMs) ? new Date() : new Date(snapTsMs);
    $("utc-clock").textContent = dt.toLocaleTimeString();

    const livePill = $("top-live-pill");
    const liveView = $("view-live");
    if (isStale) {
      livePill.className = "top-pill err";
      liveView.classList.add("is-stale");
    } else {
      livePill.className = "top-pill live";
      liveView.classList.remove("is-stale");
    }

    const dbs = snap.databases || {};
    const primary = dbs.primary || {};
    const repA = dbs.replica_a || {};
    const repB = dbs.replica_b || {};
    const ha = snap.haproxy || {};
    const tel = snap.telemetry || {};
    const hosts = snap.hosts || {};
    const hist = snap.history || [];

    // Header status pills & context strip
    const upCount = [primary, repA, repB].filter((d) => d.status === "online").length;
    const topNodes = $("top-nodes");
    topNodes.textContent = `${upCount}/3 DB NODES UP`;
    topNodes.className = `top-pill ${upCount === 3 ? "live" : upCount > 0 ? "warn" : "err"}`;

    const pgVerShort = primary.version ? (String(primary.version).match(/PostgreSQL\s+[\d.]+/)?.[0] || "PG 18") : "PG 18";
    $("top-pg").textContent = `${pgVerShort} · ${primary.database || "coffee_db"}`;

    if (primary.status === "online") {
      const addr = primary.server_addr ? primary.server_addr.split("/")[0] : "localhost";
      const repInfo =
        upCount > 1
          ? `${upCount - 1} read replica(s) online`
          : "Single Primary connected (Gate 3 mode — ready for Gate 4 replicas)";
      $("mode-summary").textContent = `Connected read-only to Primary (${addr}) · ${repInfo}`;
    } else {
      $("mode-summary").textContent = `Primary status: ${humanStatus(primary.status)}${primary.error ? " — " + primary.error : ""}`;
    }

    // Banner for stale snapshots, collector errors, unsafe_config, or offline primary
    const banner = $("setup-banner");
    const alerts = [];
    if (snap.collector_error) {
      alerts.push(`<strong>Collector error:</strong> ${esc(snap.collector_error)}`);
    }
    if (ageMs > 3 * pollMs) {
      alerts.push(`<strong>STALE DATA:</strong> Last snapshot was ${(ageMs / 1000).toFixed(1)}s ago (> 3x ${(pollMs / 1000).toFixed(0)}s poll interval).`);
    }
    if (primary.status === "offline" || primary.status === "timeout" || primary.status === "driver_missing" || primary.status === "unsafe_config") {
      alerts.push(`<strong>Primary PostgreSQL (${esc(primary.status)}):</strong> ${esc(primary.error || "Unable to connect")}`);
    }
    if (ha.status === "error" || ha.status === "timeout") {
      alerts.push(`<strong>HAProxy stats (${esc(ha.status)}):</strong> ${esc(ha.error || "Invalid ;csv response")}`);
    }
    if (alerts.length > 0) {
      banner.classList.remove("is-hidden");
      banner.innerHTML = alerts.join(" &nbsp;|&nbsp; ");
    } else {
      banner.classList.add("is-hidden");
    }

    // TOP 6 KPI CARDS
    $("kpi-rps").textContent = primary.tps !== null && primary.tps !== undefined ? `${fmtNum(primary.tps, 1)} tps` : "--";
    $("kpi-rps-sub").textContent = primary.status === "online" ? `Commits: ${fmtNum(primary.xact_commit)} · Rollbacks: ${fmtNum(primary.xact_rollback)}` : "Waiting for Primary";
    renderMiniSpark("spark-rps", hist.map((h) => h.primary_tps), "#2349bf", "rgba(35,73,191,0.12)");

    const topQ = (primary.top_queries || [])[0];
    const httpP95 = tel.http_latency?.p95_ms;
    const latVal = httpP95 !== null && httpP95 !== undefined ? httpP95 : topQ?.mean_ms;
    const cardLat = $("card-lat");
    if (latVal !== null && latVal !== undefined) {
      const slow = Number(latVal) >= 100;
      cardLat.classList.toggle("alert", slow);
      $("kpi-lat").textContent = `${fmtNum(latVal, 1)} ms`;
      $("kpi-lat").className = `kpi-val mono ${slow ? "write" : "ok"}`;
      $("chip-lat").textContent = slow ? "SLOW" : "FAST";
      $("chip-lat").className = `kpi-chip ${slow ? "chip-write" : "chip-ok"}`;
      $("kpi-lat-sub").textContent = httpP95 !== null && httpP95 !== undefined ? "FastAPI HTTP p95" : "Top pg_stat_statements mean";
    } else {
      cardLat.classList.remove("alert");
      $("kpi-lat").textContent = "--";
      $("kpi-lat").className = "kpi-val mono";
      $("chip-lat").textContent = primary.pg_stat_statements_status === "not_enabled" ? "NO PGSS" : "WAIT";
      $("chip-lat").className = "kpi-chip chip-blue";
      $("kpi-lat-sub").textContent =
        primary.pg_stat_statements_status === "not_enabled"
          ? "Enable pg_stat_statements on Primary"
          : "Waiting for query telemetry";
    }
    renderMiniSpark("spark-lat", hist.map((h) => h.latency_ms), "#137347", "rgba(19,115,71,0.12)");

    const slots = primary.replication_slots || [];
    const streams = primary.replication || [];
    const retainedBytes = slots.reduce((a, s) => a + Number(s.retained_wal_bytes || 0), 0);
    const hasInactiveSlot = slots.some((s) => !s.active);
    $("card-lag").classList.toggle("alert", hasInactiveSlot);
    if (streams.length > 0 || slots.length > 0) {
      $("kpi-lag").textContent = fmtBytes(retainedBytes);
      $("kpi-lag").className = `kpi-val mono ${hasInactiveSlot ? "write" : "ok"}`;
      $("chip-lag").textContent = hasInactiveSlot ? "BUFFER" : "SYNCED";
      $("chip-lag").className = `kpi-chip ${hasInactiveSlot ? "chip-gold" : "chip-ok"}`;
      $("kpi-lag-sub").textContent = `${streams.length} streaming · ${slots.length} slot(s)`;
    } else {
      $("kpi-lag").textContent = primary.status === "online" ? "Not connected" : "--";
      $("kpi-lag").className = "kpi-val mono";
      $("chip-lag").textContent = "GATE 4";
      $("chip-lag").className = "kpi-chip chip-blue";
      $("kpi-lag-sub").textContent = "Replicas not connected yet";
    }
    renderMiniSpark("spark-lag", hist.map((h) => h.retained_wal_kb), hasInactiveSlot ? "#d49b00" : "#137347", "rgba(19,115,71,0.12)");

    const locks = primary.waiting_locks || [];
    const lockWaiters = locks.filter((l) => l.wait_event_type === "Lock").length;
    $("card-locks").classList.toggle("alert", lockWaiters > 0);
    $("kpi-locks").textContent = `${lockWaiters} waiting`;
    $("kpi-locks-sub").textContent = `${locks.length} active queries · ${fmtNum(primary.deadlocks)} deadlocks`;
    renderMiniSpark("spark-locks", hist.map((h) => h.locks_count), "#c0281c", "rgba(192,40,28,0.12)");

    const priHost = hosts.primary || {};
    const repAHost = hosts.replica_a || {};
    const repBHost = hosts.replica_b || {};
    if (priHost.status === "online") {
      const highCpu = Number(priHost.cpu_pct) >= 75;
      $("card-cpu").classList.toggle("alert", highCpu);
      $("kpi-cpu").textContent = `${fmtNum(priHost.cpu_pct, 1)}%`;
      $("kpi-cpu").className = `kpi-val mono ${highCpu ? "write" : ""}`;
      $("kpi-cpu-sub").textContent = `${priHost.hostname || "Windows 3"} · RAM ${fmtNum(priHost.ram_pct, 0)}%`;
    } else {
      $("card-cpu").classList.remove("alert");
      $("kpi-cpu").textContent = "--";
      $("kpi-cpu-sub").textContent = "Not connected (node_agent.py)";
    }
    renderCpuHistogram(hist.map((h) => h.primary_cpu_pct));

    if (primary.buffer_hit_ratio_pct !== null && primary.buffer_hit_ratio_pct !== undefined) {
      const lowHit = Number(primary.buffer_hit_ratio_pct) < 90;
      $("kpi-cache").textContent = `${fmtNum(primary.buffer_hit_ratio_pct, 2)}%`;
      $("kpi-cache").className = `kpi-val mono ${lowHit ? "write" : "ok"}`;
      $("chip-cache").className = `kpi-chip ${lowHit ? "chip-write" : "chip-ok"}`;
    } else {
      $("kpi-cache").textContent = "--";
    }
    renderMiniSpark("spark-cache", hist.map((h) => h.primary_hit_pct), "#112d88", "rgba(17,45,136,0.12)");

    // TOPOLOGY SVG NODES & STATUS LEDS
    $("led-api").setAttribute("fill", dotColor(tel.status));
    $("svg-api-stat").textContent =
      tel.status === "online"
        ? tel.mode === "health_only"
          ? `Win1 Online · /api/v1/health OK (${fmtNum(tel.health_rtt_ms, 1)} ms)`
          : `Win1 Online · p95 ${fmtNum(tel.http_latency?.p95_ms, 1)} ms`
        : `Windows 1 · ${humanStatus(tel.status)}`;

    $("led-hap").setAttribute("fill", dotColor(ha.status));
    $("svg-hap-stat").textContent =
      ha.status === "online"
        ? `W :5433 (${ha.write?.total_conn ?? 0})  |  R :5434 (${ha.read?.total_conn ?? 0})`
        : `HAProxy (:5433 / :5434) · ${humanStatus(ha.status)}`;

    $("led-pri").setAttribute("fill", dotColor(primary.status));
    $("svg-pri-stat").textContent =
      primary.status === "online"
        ? `Win3 (RW) · ${fmtNum(primary.tps, 1)} tps · ${primary.active_connections}/${primary.max_connections ?? "?"} conns`
        : `Status: ${humanStatus(primary.status)}`;
    $("svg-pri-sub").textContent = primary.current_wal_lsn ? `WAL ${primary.current_wal_lsn}` : "Win3 (RW) · Authoritative Stock";

    const readMap = {};
    for (const srv of ha.read?.servers || []) {
      if (isReplicaBName(srv.name)) readMap.replica_b = srv;
      else readMap.replica_a = srv;
    }

    function updateReplicaSvg(key, db, ledId, rectId, statId, subId, walWireId, readWireId, hostLabel) {
      const haSrv = readMap[key];
      const down = db.status === "offline" || db.status === "timeout" || db.status === "unsafe_config" || Boolean(haSrv?.is_down) || isDownStatus(haSrv?.status);
      $(ledId).setAttribute("fill", dotColor(down ? "offline" : db.status));
      $(rectId).setAttribute("stroke", down ? "#c0281c" : "#2349bf");
      $(rectId).setAttribute("stroke-dasharray", down ? "5 4" : "");
      $(readWireId).setAttribute("opacity", down ? "0.25" : "1");
      $(walWireId).setAttribute("opacity", down ? "0.25" : "1");
      const winPct = haSrv?.window_share_pct;
      const share = winPct !== null && winPct !== undefined ? ` · ${winPct}% new reads` : "";
      if (down) {
        $(statId).textContent = `${hostLabel} · ${haSrv?.status ? humanStatus(haSrv.status) : "OFFLINE (STOPPED)"}`;
      } else if (db.status === "online") {
        $(statId).textContent = `${hostLabel} · ${db.active_connections}/${db.max_connections ?? "?"} conns${share}`;
      } else {
        $(statId).textContent = `Status: ${humanStatus(db.status)}`;
      }
      $(subId).textContent =
        db.status === "online"
          ? `Cache Hit ${fmtNum(db.buffer_hit_ratio_pct, 1)}% · ${(db.subscriptions || []).length} sub`
          : `${hostLabel} · Logical Subscriber`;
    }

    updateReplicaSvg("replica_a", repA, "led-repa", "rect-repa", "svg-repa-stat", "svg-repa-sub", "wire-wal-replica-a", "wire-read-replica-a", "Mac M2");
    updateReplicaSvg("replica_b", repB, "led-repb", "rect-repb", "svg-repb-stat", "svg-repb-sub", "wire-wal-replica-b", "wire-read-replica-b", "Win4");

    const streaming = streams.filter((s) => String(s.state || "").toLowerCase() === "streaming");
    $("wire-wal-replica-a").classList.toggle("is-streaming", streaming.some((s) => !isReplicaBName(s.application_name)));
    $("wire-wal-replica-b").classList.toggle("is-streaming", streaming.some((s) => isReplicaBName(s.application_name)));
    $("svg-wal-label").textContent =
      streaming.length > 0 ? `WAL Bus (coffee_pub) · ${streaming.length} STREAMING` : "WAL Logical Replication Bus (coffee_pub)";

    // Real-delta-only wire pulses
    const recentEvents = snap.recent_wire_events || [];
    for (const ev of recentEvents) {
      if (!ev.event_id || state.seenWireEventIds.has(ev.event_id)) continue;
      state.seenWireEventIds.add(ev.event_id);
      fireWirePulse(ev);
    }
    if (state.seenWireEventIds.size > 250) {
      state.seenWireEventIds = new Set(Array.from(state.seenWireEventIds).slice(-120));
    }

    // RIGHT PANEL: HAPROXY + REPLICATION + ENGINE VITALS
    const setNodeRow = (badgeId, connId, db, haSrv, isWrite) => {
      const st = haSrv ? haSrv.status : db.status;
      const b = $(badgeId);
      b.textContent = humanStatus(st).toUpperCase();
      b.className = `badge ${statusBadgeClass(st)}`;
      if (haSrv) {
        if (isWrite) {
          $(connId).textContent = `${fmtNum(haSrv.current_conn)} cur / ${fmtNum(haSrv.total_conn)} tot`;
        } else {
          const pctTxt =
            haSrv.window_share_pct !== null && haSrv.window_share_pct !== undefined
              ? `${haSrv.window_share_pct}% new`
              : "no new reads";
          $(connId).textContent = `+${fmtNum(haSrv.delta_conn)} new (${pctTxt}) · ${fmtNum(haSrv.total_conn)} tot`;
        }
      } else if (db.status === "online") {
        $(connId).textContent = `${db.active_connections}/${db.max_connections ?? "?"} conns · ${fmtNum(db.tps, 1)} tps`;
      } else {
        $(connId).textContent = "Not connected";
      }
    };
    setNodeRow("badge-pri", "t-pri-conn", primary, ha.status === "online" ? ha.write : null, true);
    setNodeRow("badge-repa", "t-repa-conn", repA, readMap.replica_a || null, false);
    setNodeRow("badge-repb", "t-repb-conn", repB, readMap.replica_b || null, false);

    if (ha.status === "online" && (ha.read?.servers || []).length > 0) {
      const sA = readMap.replica_a?.window_share_pct;
      const sB = readMap.replica_b?.window_share_pct;
      if (sA === null || sA === undefined) {
        $("split-a").style.width = "0%";
        $("split-b").style.width = "0%";
        $("split-label").textContent = "No new reads in window";
      } else {
        const bVal = sB !== null && sB !== undefined ? sB : 0;
        $("split-a").style.width = `${sA}%`;
        $("split-b").style.width = `${bVal}%`;
        $("split-label").textContent = `Rep A ${sA}% · Rep B ${bVal}% (${fmtNum(ha.read?.window_total_delta_conn)} new)`;
      }
    } else {
      $("split-a").style.width = "0%";
      $("split-b").style.width = "0%";
      $("split-label").textContent =
        ha.status === "error"
          ? "Invalid HAProxy ;csv response"
          : "Not connected (waiting for Diane HAProxy :5434)";
    }

    $("pub-lsn").textContent = `WAL LSN: ${primary.current_wal_lsn || "--"}`;
    const slotByName = {};
    for (const sl of slots) slotByName[sl.slot_name] = sl;
    const repRows = [];
    for (const r of streams) {
      const sl = slotByName[r.application_name];
      const hasLag = r.replay_lag_bytes !== null && r.replay_lag_bytes !== undefined;
      const lagCls = !hasLag ? "" : Number(r.replay_lag_bytes) > 0 ? "c-gold" : "c-ok";
      const walStatusTag = sl?.wal_status ? ` (${sl.wal_status})` : "";
      repRows.push(
        `<tr>
          <td>${esc(r.application_name)}</td>
          <td class="c-ok">${esc(r.state)}</td>
          <td>${esc(r.replay_lsn || "--")}</td>
          <td class="${lagCls}">${hasLag ? fmtBytes(r.replay_lag_bytes) : "--"}</td>
          <td class="c-gold">${sl ? fmtBytes(sl.retained_wal_bytes) + esc(walStatusTag) : "--"}</td>
        </tr>`
      );
    }
    for (const sl of slots) {
      if (streams.some((r) => r.application_name === sl.slot_name)) continue;
      const walStatusTag = sl.wal_status ? ` (${sl.wal_status})` : "";
      repRows.push(
        `<tr>
          <td>${esc(sl.slot_name)}</td>
          <td class="${sl.active ? "c-ok" : "c-write"}">${sl.active ? "active" : "offline"}</td>
          <td>${esc(sl.confirmed_flush_lsn || sl.restart_lsn || "--")}</td>
          <td class="${sl.active ? "c-ok" : "c-write"}">${fmtBytes(sl.retained_wal_bytes)}</td>
          <td class="c-gold">${fmtBytes(sl.retained_wal_bytes)}${esc(walStatusTag)}</td>
        </tr>`
      );
    }
    $("tbody-replication").innerHTML =
      repRows.length > 0
        ? repRows.join("")
        : `<tr><td colspan="5" style="text-align:center;color:var(--soft);">Not connected — waiting for Diane (Rep A) &amp; Rei (Rep B).</td></tr>`;

    $("db-addr").textContent = primary.server_addr ? `Host: ${primary.server_addr.split("/")[0]}` : "6 Published Tables";
    $("db-tps").textContent = primary.tps !== null && primary.tps !== undefined ? `${fmtNum(primary.tps, 1)} /s` : "--";
    $("db-rb").textContent = primary.status === "online" ? fmtNum(primary.xact_rollback) : "--";
    $("db-conns").textContent = primary.status === "online" ? `${primary.active_connections} / ${primary.max_connections ?? "?"}` : "--";
    $("db-deadlocks").textContent = primary.status === "online" ? fmtNum(primary.deadlocks) : "--";

    // BOTTOM PANEL 1: QUERY LATENCY GRAPH + TOP SLOWEST QUERIES (pg_stat_statements)
    renderLatGraph(hist);
    const topQueries = primary.top_queries || [];
    if (topQueries.length > 0) {
      $("tbody-slow-queries").innerHTML = topQueries
        .slice(0, 4)
        .map(
          (q) => `<tr>
            <td title="${esc(q.query)}">${esc(String(q.query || "").slice(0, 32))}</td>
            <td>${fmtNum(q.calls)}</td>
            <td class="${Number(q.mean_ms) >= 100 ? "c-write" : "c-ok"}">${fmtNum(q.mean_ms, 1)} ms</td>
          </tr>`
        )
        .join("");
    } else if (primary.pg_stat_statements_status === "not_enabled") {
      $("tbody-slow-queries").innerHTML = `<tr><td colspan="3" style="text-align:center;color:var(--soft);">pg_stat_statements not enabled on Primary.</td></tr>`;
    } else {
      $("tbody-slow-queries").innerHTML = `<tr><td colspan="3" style="text-align:center;color:var(--soft);">No query stats recorded yet.</td></tr>`;
    }

    // BOTTOM PANEL 2: HOST CPU / RAM PER LAPTOP (psutil)
    renderCpuGraph(hist);
    const laptopOrder = [
      ["primary", "Win3 Primary"],
      ["replica_a", "Mac M2 Rep A"],
      ["replica_b", "Win4 Rep B"],
      ["api", "Win1 FastAPI"],
      ["monitor", "Win2 Monitor"],
    ];
    $("tbody-hosts").innerHTML = laptopOrder
      .map(([key, label]) => {
        const h = hosts[key];
        if (h && h.status === "online") {
          return `<tr>
            <td><strong>${label}</strong></td>
            <td class="${Number(h.cpu_pct) >= 75 ? "c-write" : "c-ok"}">${fmtNum(h.cpu_pct, 1)}%</td>
            <td>${fmtNum(h.ram_pct, 0)}%</td>
          </tr>`;
        }
        if (h && h.status === "error") {
          return `<tr>
            <td>${label}</td>
            <td colspan="2" class="c-write" title="${esc(h.error || "")}">ERROR</td>
          </tr>`;
        }
        if (h && h.status === "timeout") {
          return `<tr>
            <td>${label}</td>
            <td colspan="2" class="c-write" title="${esc(h.error || "")}">TIMEOUT</td>
          </tr>`;
        }
        return `<tr>
          <td>${label}</td>
          <td colspan="2" style="color:var(--soft);">${h && h.status === "offline" ? "Offline" : "Not connected"}</td>
        </tr>`;
      })
      .join("");

    const activeHost = priHost.status === "online" ? priHost : hosts.monitor?.status === "online" ? hosts.monitor : Object.values(hosts).find((h) => h.status === "online");
    if (activeHost) {
      const diskTot = Number(activeHost.disk_read_mb_s || 0) + Number(activeHost.disk_write_mb_s || 0);
      const netKb = Number(activeHost.net_rx_kb_s || 0) + Number(activeHost.net_tx_kb_s || 0);
      $("hw-ram").textContent = `${fmtNum(activeHost.ram_pct, 0)}%`;
      $("bar-ram").style.width = `${Math.min(100, Number(activeHost.ram_pct || 0))}%`;
      $("hw-disk").textContent = `${diskTot.toFixed(1)} MB/s`;
      $("bar-disk").style.width = `${Math.min(100, Math.round(diskTot * 1.5))}%`;
      $("hw-net").textContent = netKb >= 1024 ? `${(netKb / 1024).toFixed(1)} MB/s` : `${netKb.toFixed(0)} KB/s`;
      $("bar-net").style.width = `${Math.min(100, Math.round(netKb / 20))}%`;
    } else {
      $("hw-ram").textContent = "--";
      $("hw-disk").textContent = "--";
      $("hw-net").textContent = "--";
    }

    // BOTTOM PANEL 3: TABLE GROWTH & STORAGE
    const tables = primary.tables || [];
    $("tables-tag").textContent = primary.status === "online" ? `${tables.length} Tables Live` : "Option B · 7 Tables";
    if (tables.length > 0) {
      const maxMb = Math.max(...tables.map((t) => Number(t.total_mb || 0)), 0.01);
      const fills = ["fill-blue", "fill-deep", "fill-ok", "fill-gold", "fill-gold", "fill-blue", "fill-deep"];
      $("table-bars").innerHTML = tables
        .slice(0, 7)
        .map((t, i) => {
          const pct = Math.max(4, Math.min(100, Math.round((Number(t.total_mb || 0) / maxMb) * 100)));
          const sizeTxt = t.total_mb >= 1 ? `${t.total_mb.toFixed(1)} MB` : `${Math.round(t.total_mb * 1024)} KB`;
          return `<div>
            <div class="bar-item-head">
              <span class="mono">${esc(t.table_name)} <span style="color:var(--soft);font-size:10px;">(S:${fmtNum(t.seq_scan)} / I:${fmtNum(t.idx_scan)})</span></span>
              <strong class="mono">${fmtNum(t.live_rows)} (${sizeTxt})</strong>
            </div>
            <div class="bar-track"><div class="bar-fill ${fills[i % fills.length]}" style="width:${pct}%;"></div></div>
          </div>`;
        })
        .join("");
    } else {
      $("table-bars").innerHTML = `<div class="log-empty">Waiting for Primary PostgreSQL connection...</div>`;
    }

    // BOTTOM PANEL 4: LIVE QUERY & TRAFFIC STREAM
    const logLines = [];
    for (const ev of recentEvents.slice(-5).reverse()) {
      const cls = ev.kind === "wal" ? "c-ok" : ev.kind === "write" ? "c-write" : "c-blue";
      logLines.push(`<div class="log-line"><span class="${cls}">[${ev.kind.toUpperCase()} -> ${esc(ev.target)}]</span><span style="color:var(--muted);">${esc(ev.label)}</span></div>`);
    }
    for (const lk of locks.slice(0, 6)) {
      const isLock = lk.wait_event_type === "Lock";
      const cls = isLock ? "c-write" : "c-blue";
      const tag = isLock ? `LOCK:${lk.wait_event}` : `PID ${lk.pid}`;
      logLines.push(`<div class="log-line"><span class="${cls}">${esc(tag)} · ${esc(String(lk.query || "").slice(0, 34))}</span><span style="color:var(--muted);">${fmtNum(lk.duration_ms, 1)} ms</span></div>`);
    }
    $("log-feed").innerHTML =
      logLines.length > 0
        ? logLines.join("")
        : `<div class="log-empty">Idle — zero fake pulses. Connected to ${primary.status === "online" ? "Primary coffee_db" : "no DB yet"}; waiting for active queries or traffic deltas.</div>`;
  }

  async function fetchSnapshot() {
    try {
      const resp = await fetch("/api/monitor/snapshot", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      renderSnapshot(await resp.json());
    } catch (err) {
      $("mode-summary").textContent = `Monitor server unreachable: ${err.message}`;
      $("top-live-pill").className = "top-pill err";
      $("view-live").classList.add("is-stale");
    }
  }

  async function loadGate3Benchmarks() {
    const box = $("gate3-content");
    const cmpBox = $("gate3-compare-box");
    try {
      const resp = await fetch("/api/monitor/benchmarks", { cache: "no-store" });
      const payload = await resp.json();
      $("gate3-dir-label").textContent = payload.directory || "benchmarks/results";

      if (payload.comparison && (payload.comparison.comparisons || []).length > 0) {
        const cmp = payload.comparison;
        const warnings = cmp.warnings || [];
        const isInvalid = warnings.length > 0;
        const warnHtml = isInvalid
          ? `<div class="invalid-pair-box">
              <strong>INVALID PAIR (${warnings.length} validation warning${warnings.length === 1 ? "" : "s"}) — speedup hidden until fixed:</strong>
              <ul>${warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>
            </div>`
          : "";
        const rowsHtml = cmp.comparisons
          .map(
            (r) => `<tr>
              <td><strong>${esc(r.title)}</strong></td>
              <td class="mono">${esc(r.plan_before)}</td>
              <td class="mono c-ok">${esc(r.plan_after)}</td>
              <td class="mono">${r.client_rtt_warm_median_before_ms} ms</td>
              <td class="mono c-ok">${r.client_rtt_warm_median_after_ms} ms</td>
              <td class="mono ${isInvalid ? "c-write" : "c-blue"}"><strong>${isInvalid ? "INVALID" : r.speedup_x !== null ? r.speedup_x + "x" : "--"}</strong></td>
            </tr>`
          )
          .join("");
        cmpBox.classList.remove("is-hidden");
        cmpBox.innerHTML = `<div class="sub-section" style="margin-bottom:10px;">
          <div class="sub-title">
            <span>Automatic Before vs. After Comparison (${esc(cmp.baseline_revision)} -> ${esc(cmp.optimized_revision)})</span>
            <span class="badge ${isInvalid ? "badge-down" : "badge-up"}">${isInvalid ? "INVALID PAIR" : "0 WARNINGS"}</span>
          </div>
          ${warnHtml}
          <table class="ops-table">
            <thead><tr><th>Scenario</th><th>Plan Before</th><th>Plan After</th><th>Warm Median Before</th><th>Warm Median After</th><th>Speedup</th></tr></thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>`;
      } else {
        cmpBox.classList.add("is-hidden");
        cmpBox.innerHTML = "";
      }

      const runs = payload.runs || [];
      if (runs.length === 0) {
        box.innerHTML = `<div class="empty-state-box">
          <h3>No Gate 3 benchmark JSON files saved yet</h3>
          <p>Run <code>benchmarks\\run_sql_benchmarks.py run --phase baseline --iterations 20 --out benchmarks\\results\\baseline.json</code> (and <code>--phase indexed</code> after Migration #2) to populate real Before vs. After speedup results here.</p>
        </div>`;
        return;
      }
      box.innerHTML = runs
        .map(
          (r) => `<div class="panel">
            <div class="panel-head"><h3 class="panel-title">${esc(r.file)}</h3><span class="badge ${r.error ? "badge-down" : "badge-up"}">${r.error ? "ERROR" : "REAL JSON"}</span></div>
            <pre class="bench-pre mono">${esc(r.error ? r.error : JSON.stringify(r.data, null, 2))}</pre>
          </div>`
        )
        .join("");
    } catch (err) {
      box.innerHTML = `<div class="empty-state-box"><h3>Could not load benchmarks</h3><p>${esc(err.message)}</p></div>`;
    }
  }

  function bindEvents() {
    document.querySelectorAll(".act-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.view;
        document.querySelectorAll(".act-btn").forEach((b) => {
          const on = b === btn;
          b.classList.toggle("active", on);
          b.setAttribute("aria-selected", String(on));
        });
        $("view-live").classList.toggle("is-hidden", target !== "live");
        $("view-gate3").classList.toggle("is-hidden", target !== "gate3");
        if (target === "gate3") loadGate3Benchmarks();
      });
    });

    $("btn-toggle-poll").addEventListener("click", (e) => {
      state.paused = !state.paused;
      e.currentTarget.setAttribute("aria-pressed", String(state.paused));
      e.currentTarget.textContent = state.paused ? "Resume" : "Pause";
      if (!state.paused) fetchSnapshot();
    });

    $("btn-refresh").addEventListener("click", () => fetchSnapshot());
    $("btn-reload-gate3").addEventListener("click", () => loadGate3Benchmarks());
  }

  window.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    fetchSnapshot();
    state.timerId = window.setInterval(() => {
      if (!state.paused) fetchSnapshot();
    }, POLL_MS);
  });
})();
