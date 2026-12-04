const LS_SYMBOL = "cryptobot.symbol";
const LS_TF = "cryptobot.tf";
const VALID_TFS = ["5m", "15m", "1h", "4h"];
const QUOTES = ["USDT", "USDC", "FDUSD", "BUSD", "TUSD", "EUR", "BTC", "ETH"];

const COLORS = {
  up: "#f9c97c",
  down: "#f2609c",
  pos: "#42dcae",
  neg: "#ff6f9e",
  emaFast: "#c4a8ff",
  emaSlow: "#5fd4ff",
  emaTrend: "rgba(255,255,255,0.75)",
  donchian: "#ffbf5e",
  text: "#9c9fcf",
  grid: "rgba(255,255,255,0.045)",
};

const COIN_META = {
  BTC: { glyph: "₿", bg: "linear-gradient(135deg,#f7931a,#ffb547)" },
  ETH: { glyph: "Ξ", bg: "linear-gradient(135deg,#627eea,#9aaeff)" },
  SOL: { glyph: "S", bg: "linear-gradient(135deg,#9945ff,#14f195)" },
  BNB: { glyph: "B", bg: "linear-gradient(135deg,#f3ba2f,#ffd666)", color: "#1e1a0a" },
  XRP: { glyph: "X", bg: "linear-gradient(135deg,#2b3240,#596377)" },
  AVAX: { glyph: "A", bg: "linear-gradient(135deg,#e84142,#ff7f80)" },
  LINK: { glyph: "L", bg: "linear-gradient(135deg,#2a5ada,#5e8dff)" },
  SUI: { glyph: "S", bg: "linear-gradient(135deg,#4da2ff,#93d0ff)" },
  DOGE: { glyph: "Ð", bg: "linear-gradient(135deg,#c2a633,#ead27a)", color: "#2a2208" },
  ADA: { glyph: "₳", bg: "linear-gradient(135deg,#0033ad,#3f73ff)" },
  DOT: { glyph: "●", bg: "linear-gradient(135deg,#e6007a,#ff5bb0)" },
  LTC: { glyph: "Ł", bg: "linear-gradient(135deg,#345d9d,#7aa3e0)" },
  MATIC: { glyph: "M", bg: "linear-gradient(135deg,#8247e5,#b28bff)" },
};

const state = {
  selectedSymbol: localStorage.getItem(LS_SYMBOL) || null,
  selectedTf: VALID_TFS.includes(localStorage.getItem(LS_TF)) ? localStorage.getItem(LS_TF) : null,
  overview: null,
  backtests: null,
  sparklines: {},
  selectedEquitySymbol: null,
  liveChart: null,
  candleSeries: null,
  emaFastSeries: null,
  emaSlowSeries: null,
  emaTrendSeries: null,
  priceLines: [],
  equityChart: null,
  equitySeries: null,
  candleReqId: 0,
  candlesInFlight: false,
  lastChartKey: null,
  lastCandles: null,
};

/* ============================ Helpers ============================ */

const $ = (id) => document.getElementById(id);

const progress = (() => {
  let n = 0;
  return {
    start() { n += 1; $("top-progress").classList.add("active"); },
    done() { n = Math.max(0, n - 1); if (n === 0) $("top-progress").classList.remove("active"); },
  };
})();

function showToast(msg, duration = 3200) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add("hidden"), duration);
}

function setBusy(btn, busy) {
  if (!btn) return;
  btn.classList.toggle("busy", busy);
  btn.disabled = busy;
}

function setBtnLabel(btn, text) {
  const lbl = btn.querySelector(".btn-label");
  (lbl || btn).textContent = text;
}

function escapeHtml(str) {
  return String(str ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function skel(width = "100%", cls = "") {
  return `<span class="skel ${cls}" style="width:${width}"></span>`;
}

function skeletonRows(cols, rows = 3) {
  const widths = ["70%", "55%", "80%", "45%", "65%"];
  return Array.from({ length: rows })
    .map(
      (_, r) =>
        `<tr class="skel-row">${Array.from({ length: cols })
          .map((__, c) => `<td>${skel(widths[(r + c) % widths.length])}</td>`)
          .join("")}</tr>`
    )
    .join("");
}

function splitSymbol(sym) {
  const s = String(sym || "").toUpperCase();
  for (const q of QUOTES) {
    if (s.length > q.length && s.endsWith(q)) return { base: s.slice(0, -q.length), quote: q };
  }
  return { base: s, quote: "" };
}

function pairLabel(sym) {
  const { base, quote } = splitSymbol(sym);
  return quote ? `${base}/${quote}` : base;
}

function coinIcon(sym, extraCls = "") {
  const { base } = splitSymbol(sym);
  const meta = COIN_META[base] || { glyph: base.charAt(0) || "?", bg: "linear-gradient(135deg,#4b4f8f,#7a7fd0)" };
  const color = meta.color ? `color:${meta.color};` : "";
  return `<span class="coin ${extraCls}" style="background:${meta.bg};${color}">${meta.glyph}</span>`;
}

function fmtPrice(val) {
  if (val === null || val === undefined || isNaN(val)) return "—";
  const n = Number(val);
  if (n >= 1000) return n.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (n >= 10) return n.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
  return n.toLocaleString("fr-FR", { minimumFractionDigits: 4, maximumFractionDigits: 6 });
}

function fmtNum(val, signed = false) {
  if (val === null || val === undefined || isNaN(val)) return "—";
  const n = Number(val);
  const sign = signed && n > 0 ? "+" : "";
  return `${sign}${n.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtUsdt(val, signed = false) {
  const s = fmtNum(val, signed);
  return s === "—" ? s : `${s} USDT`;
}

function fmtPct(val, signed = true) {
  if (val === null || val === undefined || isNaN(val)) return "—";
  const n = Number(val);
  const sign = signed && n > 0 ? "+" : "";
  return `${sign}${n.toFixed(2)}%`;
}

function fmtShortDate(iso) {
  if (!iso) return "—";
  return String(iso).replace("T", " ").slice(0, 16);
}

function signClass(val) {
  const n = Number(val);
  if (n > 0) return "pos";
  if (n < 0) return "neg";
  return "";
}

function setChangeBadge(el, pct) {
  if (pct === null || pct === undefined || isNaN(pct)) {
    el.className = "change-badge";
    el.textContent = "";
    return;
  }
  const n = Number(pct);
  el.className = `change-badge ${n > 0 ? "up" : n < 0 ? "down" : ""}`;
  el.textContent = `${Math.abs(n).toFixed(2)}%`;
}

function pricePrecision(price) {
  const p = Math.abs(Number(price) || 0);
  if (p >= 1000) return 2;
  if (p >= 10) return 3;
  if (p >= 1) return 4;
  if (p >= 0.01) return 5;
  return 7;
}

function biasBadge(bias, enabled) {
  if (!enabled || bias === "flat") return `<span class="badge badge-muted">Flat</span>`;
  if (bias === "long_only") return `<span class="badge badge-ok">Long only</span>`;
  if (bias === "short_only") return `<span class="badge badge-danger">Short only</span>`;
  return `<span class="badge badge-info">Long + Short</span>`;
}

function htfRegimeBadge(htf) {
  if (!htf) return `<span class="badge badge-muted">4h —</span>`;
  const tf = htf.timeframe || "4h";
  const ema200Txt = htf.ema_trend ? ` | EMA200 ${fmtPrice(htf.ema_trend)}` : "";
  const tip = `${tf}: Close ${fmtPrice(htf.close)} | EMA20 ${fmtPrice(htf.ema_fast)} | EMA50 ${fmtPrice(htf.ema_slow)}${ema200Txt} | ADX ${htf.adx}`;
  if (htf.regime === "BULL") {
    const cls = htf.long_ready ? "badge-ok" : "badge-info";
    return `<span class="badge ${cls}" title="${tip}">${tf} Bull${htf.long_ready ? " ✓" : ""}</span>`;
  }
  if (htf.regime === "BEAR") {
    const cls = htf.short_ready ? "badge-danger" : "badge-paper";
    return `<span class="badge ${cls}" title="${tip}">${tf} Bear${htf.short_ready ? " ✓" : ""}</span>`;
  }
  return `<span class="badge badge-muted" title="${tip}">${tf} Neutre</span>`;
}

/* Smooth SVG sparkline (Catmull-Rom → Bézier) */
function sparklineSvg(values, sym) {
  if (!values || values.length < 2) {
    return `<span class="skel spark" style="height:28px;align-self:center"></span>`;
  }
  const w = 96, h = 40, pad = 4;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => [
    pad + (i / (values.length - 1)) * (w - pad * 2),
    pad + (1 - (v - min) / span) * (h - pad * 2),
  ]);
  let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] || p2;
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6];
    const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
    d += ` C${c1[0].toFixed(1)},${c1[1].toFixed(1)} ${c2[0].toFixed(1)},${c2[1].toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)}`;
  }
  const up = values[values.length - 1] >= values[0];
  const color = up ? COLORS.up : COLORS.down;
  const id = `sg-${sym}`;
  const [lx, ly] = pts[pts.length - 1];
  return `
    <svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true">
      <defs>
        <linearGradient id="${id}" x1="0" x2="1" y1="0" y2="0">
          <stop offset="0%" stop-color="${color}" stop-opacity="0.15"/>
          <stop offset="100%" stop-color="${color}" stop-opacity="1"/>
        </linearGradient>
      </defs>
      <path d="${d}" fill="none" stroke="url(#${id})" stroke-width="1.8" stroke-linecap="round"/>
      <circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.4" fill="#14163a" stroke="${color}" stroke-width="1.6"/>
    </svg>`;
}

/* ============================ Charts ============================ */

function chartBaseOptions() {
  return {
    layout: {
      background: { type: "solid", color: "transparent" },
      textColor: COLORS.text,
      fontFamily: getComputedStyle(document.body).fontFamily,
      fontSize: 11,
    },
    grid: { vertLines: { color: "transparent" }, horzLines: { color: COLORS.grid } },
    timeScale: { timeVisible: true, secondsVisible: false, borderVisible: false },
    rightPriceScale: { borderVisible: false },
    crosshair: {
      mode: LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: "rgba(255,255,255,0.25)", labelBackgroundColor: "#2c2366" },
      horzLine: { color: "rgba(255,255,255,0.25)", style: 2, labelBackgroundColor: "#ffffff" },
    },
    handleScroll: { vertTouchDrag: false },
  };
}

function observeResize(container, chart) {
  new ResizeObserver(() => {
    if (container.clientWidth > 0 && container.clientHeight > 0) {
      chart.applyOptions({ width: container.clientWidth, height: container.clientHeight });
    }
  }).observe(container);
}

function initLiveChart() {
  const container = $("live-chart");
  if (!window.LightweightCharts) {
    container.innerHTML = `<div class="empty-cell">Bibliothèque graphique indisponible (vérifier la connexion internet).</div>`;
    return;
  }
  const chart = LightweightCharts.createChart(container, chartBaseOptions());
  state.liveChart = chart;
  state.candleSeries = chart.addCandlestickSeries({
    upColor: COLORS.up,
    downColor: COLORS.down,
    borderVisible: false,
    wickUpColor: COLORS.up,
    wickDownColor: COLORS.down,
  });
  const lineOpts = { lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
  state.emaFastSeries = chart.addLineSeries({ ...lineOpts, color: COLORS.emaFast });
  state.emaSlowSeries = chart.addLineSeries({ ...lineOpts, color: COLORS.emaSlow });
  state.emaTrendSeries = chart.addLineSeries({ ...lineOpts, color: COLORS.emaTrend, lineStyle: 2 });
  observeResize(container, chart);
}

function initEquityChart() {
  const container = $("equity-chart");
  if (!window.LightweightCharts) {
    container.innerHTML = `<div class="empty-cell">Bibliothèque graphique indisponible.</div>`;
    return;
  }
  const chart = LightweightCharts.createChart(container, chartBaseOptions());
  state.equityChart = chart;
  state.equitySeries = chart.addAreaSeries({
    lineColor: COLORS.emaFast,
    topColor: "rgba(196, 168, 255, 0.38)",
    bottomColor: "rgba(242, 96, 156, 0.02)",
    lineWidth: 2,
  });
  observeResize(container, chart);
}

/* ============================ Skeleton states ============================ */

function renderLiveSkeletons() {
  $("ticker-grid").innerHTML = Array.from({ length: 6 })
    .map(
      () => `
      <div class="ticker-card skeleton">
        <div class="ticker-top">
          <div class="ticker-id">${skel("24px", "skel-circle").replace("width:24px", "width:24px;height:24px")}${skel("64px")}</div>
          ${skel("46px")}
        </div>
        <div class="ticker-price">${skel("70%")}</div>
        <div class="ticker-bottom">
          <div class="ticker-meta" style="flex:1">${skel("80%")}${skel("55%")}</div>
          <span class="skel spark" style="height:28px;align-self:center"></span>
        </div>
      </div>`
    )
    .join("");

  $("chart-indicators").innerHTML = Array.from({ length: 5 }).map(() => `<span class="skel skel-pill"></span>`).join("");
  renderRadarSkeleton();
  $("setups-symbols-list").innerHTML = Array.from({ length: 5 })
    .map(() => `<div class="setup-row" style="pointer-events:none">${skel("55%")}${skel("60px")}</div>`)
    .join("");
  $("open-positions-body").innerHTML = skeletonRows(9, 2);
  $("live-trades-body").innerHTML = skeletonRows(9, 3);
}

function renderRadarSkeleton() {
  const col = () => `
    <div class="radar-col">
      <div class="radar-head"><span class="skel skel-circle" style="width:46px;height:46px"></span><div class="radar-title" style="flex:1">${skel("60%")}${skel("40%")}</div></div>
      <div class="radar-checks">${Array.from({ length: 4 }).map(() => `<div class="radar-item">${skel("60%")}${skel("40px")}</div>`).join("")}</div>
    </div>`;
  $("signal-radar").innerHTML = col() + col();
  $("radar-meta").innerHTML = skel("120px");
}

function renderBacktestSkeletons() {
  $("bt-summary-body").innerHTML = skeletonRows(11, 3);
  $("bt-history-body").innerHTML = skeletonRows(7, 3);
  $("bt-trades-body").innerHTML = skeletonRows(10, 4);
}

function setChartLoading(on) {
  const card = $("chart-card");
  card.classList.toggle("is-loading", on);
  card.setAttribute("aria-busy", on ? "true" : "false");
  if (on) {
    $("chart-loader-label").textContent = state.selectedSymbol
      ? `Chargement ${pairLabel(state.selectedSymbol)} · ${state.selectedTf || ""}…`
      : "Chargement du graphique…";
  }
}

/* ============================ Overview ============================ */

async function fetchOverview({ silent = true } = {}) {
  const syncDot = document.querySelector("#last-sync .sync-dot");
  syncDot.className = "sync-dot loading";
  if (!silent) progress.start();
  try {
    const resp = await fetch("/api/overview");
    if (!resp.ok) throw new Error("Erreur API /api/overview");
    const data = await resp.json();
    state.overview = data;

    let symbolChanged = false;
    const symbols = data.config.symbols || [];
    if (symbols.length && !symbols.includes(state.selectedSymbol)) {
      state.selectedSymbol = symbols[0];
      symbolChanged = true;
    }
    if (!state.selectedTf) {
      state.selectedTf = VALID_TFS.includes(data.config.timeframe) ? data.config.timeframe : "1h";
      symbolChanged = true;
    }
    if (symbolChanged) {
      persistSelection();
      syncTfButtons();
      updateChartTitle();
    }

    renderHeader(data);
    renderTickers(data);
    renderPortfolio(data);
    renderSetups(data);
    renderOpenPositions(data);
    renderLiveTrades(data);
    updateChartChange();
    syncDot.className = "sync-dot";
    return { symbolChanged };
  } catch (err) {
    syncDot.className = "sync-dot error";
    throw err;
  } finally {
    if (!silent) progress.done();
  }
}

async function fetchSparklines() {
  try {
    const resp = await fetch("/api/sparklines?timeframe=1h&points=24");
    if (!resp.ok) return;
    const data = await resp.json();
    state.sparklines = data.series || {};
    if (state.overview) renderTickers(state.overview);
  } catch (_) {
    /* sparklines are decorative */
  }
}

function renderHeader(data) {
  const isLive = data.mode === "live";
  const modeBadge = $("mode-badge");
  modeBadge.textContent = isLive ? "Live" : "Paper";
  modeBadge.className = `chip ${isLive ? "chip-live" : "chip-paper"}`;
  $("portfolio-mode-label").textContent = isLive ? "Réel" : "Paper";

  const tradingEnabled = data.daily_setups.trading_enabled;
  $("trading-state-badge").innerHTML = tradingEnabled
    ? `<span class="badge badge-ok">Actif</span>`
    : `<span class="badge badge-danger">En pause</span>`;
  const btnPause = $("btn-toggle-trading");
  setBtnLabel(btnPause, tradingEnabled ? "Pause trading" : "Reprendre trading");
  btnPause.classList.toggle("warn", !tradingEnabled);

  const running = data.bot_runner.running;
  $("runner-badge").innerHTML = running
    ? `<span class="badge badge-info">Actif · ${data.bot_runner.poll_seconds}s</span>`
    : `<span class="badge badge-muted">Arrêté</span>`;
  const chip = $("runner-chip");
  chip.classList.toggle("on", running);
  chip.querySelector(".chip-label").textContent = running ? `Bot actif · ${data.bot_runner.poll_seconds}s` : "Bot arrêté";

  const btnRunner = $("btn-toggle-runner");
  if (!btnRunner.classList.contains("busy")) {
    btnRunner.disabled = false;
    setBtnLabel(btnRunner, running ? "Arrêter le bot" : "Démarrer le bot");
    btnRunner.classList.toggle("danger", running);
  }

  const tgOn = Boolean(data.telegram_configured);
  $("telegram-badge").innerHTML = tgOn ? `<span class="badge badge-ok">Connecté</span>` : `<span class="badge badge-muted">Off</span>`;

  $("last-sync").querySelector(".chip-label").textContent = `MàJ ${new Date().toLocaleTimeString("fr-FR")}`;
}

function renderTickers(data) {
  const grid = $("ticker-grid");
  const symbols = data.config.symbols || [];
  const tickers = data.tickers || {};
  const htfMap = data.htf_status || {};
  const setups = (data.daily_setups && data.daily_setups.symbols) || {};

  grid.innerHTML = symbols
    .map((sym) => {
      const t = tickers[sym];
      const htf = htfMap[sym];
      const stp = setups[sym] || { enabled: true, bias: "long_only", risk_multiplier: 1.0 };
      const change = t ? t.change_pct_24h : null;
      const selected = sym === state.selectedSymbol ? "selected" : "";
      const adxCls = htf ? (htf.long_ready ? "htf-adx-ready" : htf.short_ready ? "htf-adx-short-ready" : "") : "";
      const adxLabel = htf ? `ADX ${htf.timeframe} ${htf.adx.toFixed(1)}` : "ADX 4h —";
      const changeHtml =
        change !== null && change !== undefined
          ? `<span class="change-badge ${change > 0 ? "up" : change < 0 ? "down" : ""}">${Math.abs(change).toFixed(2)}%</span>`
          : skel("46px");
      const tip = t ? `24h : ${fmtPrice(t.low_24h)} – ${fmtPrice(t.high_24h)}` : "";
      return `
        <button type="button" class="ticker-card ${selected}" data-symbol="${sym}" title="${tip}" aria-pressed="${selected ? "true" : "false"}">
          <div class="ticker-top">
            <div class="ticker-id">${coinIcon(sym)}<span class="ticker-symbol">${pairLabel(sym)}</span></div>
            ${changeHtml}
          </div>
          <div class="ticker-price">${t ? fmtPrice(t.price) : skel("70%")}</div>
          <div class="ticker-bottom">
            <div class="ticker-meta">
              <span class="${adxCls}" title="Seuil Long ≥ ${htf ? htf.adx_min_long : 20} | Seuil Short ≥ ${htf ? htf.adx_min_short : 25}">${adxLabel}</span>
              <span>${htfRegimeBadge(htf)} ${biasBadge(stp.bias, stp.enabled)}</span>
            </div>
            ${sparklineSvg(state.sparklines[sym], sym)}
          </div>
        </button>`;
    })
    .join("");
}

function selectSymbol(sym) {
  if (!sym || sym === state.selectedSymbol) return;
  state.selectedSymbol = sym;
  persistSelection();
  document.querySelectorAll(".ticker-card[data-symbol]").forEach((c) => {
    const on = c.dataset.symbol === sym;
    c.classList.toggle("selected", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
  document.querySelectorAll(".setup-row[data-symbol]").forEach((r) => r.classList.toggle("selected", r.dataset.symbol === sym));
  fetchCandles();
}

function renderPortfolio(data) {
  const acc = data.account;
  $("kpi-equity").textContent = fmtNum(acc.equity);
  $("kpi-cash").textContent = fmtNum(acc.cash);
  $("kv-initial").textContent = fmtNum(acc.initial_capital);

  const unrealEl = $("kpi-unrealized");
  unrealEl.textContent = fmtNum(acc.unrealized_pnl, true);
  unrealEl.className = `sub-value sub-value-sm ${signClass(acc.unrealized_pnl)}`;

  const dailyEl = $("kpi-daily-pnl");
  dailyEl.textContent = fmtNum(acc.realized_pnl_today, true);
  dailyEl.className = `sub-value sub-value-sm ${signClass(acc.realized_pnl_today)}`;

  const nPos = (acc.positions || []).length;
  $("kv-open-sub").textContent = `${nPos} position${nPos > 1 ? "s" : ""} ouverte${nPos > 1 ? "s" : ""}`;

  const maxTrades = Number(data.config.risk.max_trades_per_day) || 0;
  const opened = Number(acc.trades_opened_today) || 0;
  $("kpi-daily-trades").textContent = `${opened} / ${maxTrades}`;
  const pct = maxTrades > 0 ? Math.min(100, (opened / maxTrades) * 100) : 0;
  $("trades-meter").style.width = `${pct}%`;
  $("trades-meter-knob").style.left = `${pct}%`;
  $("trades-meter-scale").innerHTML = `<span>0</span><span>${Math.round(maxTrades / 2)}</span><span>${maxTrades}</span>`;
  const limitBadge = $("trades-limit-badge");
  const reached = maxTrades > 0 && opened >= maxTrades;
  limitBadge.textContent = reached ? "Limite atteinte" : `${Math.max(0, maxTrades - opened)} restant${maxTrades - opened > 1 ? "s" : ""}`;
  limitBadge.className = `tag ${reached ? "danger" : ""}`;

  $("kpi-live-wr").textContent = acc.closed_trades_count > 0 ? `${acc.win_rate_pct}%` : "—";
  $("kv-closed").textContent = acc.closed_trades_count;
  const realizedEl = $("kv-realized-total");
  realizedEl.textContent = fmtUsdt(acc.realized_pnl_total, true);
  realizedEl.className = signClass(acc.realized_pnl_total);
  $("kv-state-updated").textContent = acc.state_updated_at ? fmtShortDate(acc.state_updated_at) : "—";

  setChangeBadge($("portfolio-return"), acc.total_return_pct);
}

function renderSetups(data) {
  const ds = data.daily_setups;
  $("setups-updated-by").textContent = `${ds.updated_by || "—"} • ${fmtShortDate(ds.updated_at)}`;
  $("setups-notes").textContent = ds.session_notes || "Aucune note de session.";

  const symbols = data.config.symbols || [];
  $("setups-symbols-list").innerHTML = symbols
    .map((sym) => {
      const s = (ds.symbols && ds.symbols[sym]) || { enabled: true, bias: "long_only", risk_multiplier: 1.0, notes: "" };
      const risk = (s.risk_multiplier * ds.global_risk_multiplier).toFixed(2);
      return `
        <div class="setup-row ${sym === state.selectedSymbol ? "selected" : ""}" data-symbol="${sym}" title="${escapeHtml(s.notes || "")}">
          <div class="setup-row-id">
            ${coinIcon(sym)}
            <div><strong>${pairLabel(sym)}</strong><span class="muted-small">Risque ×${risk}</span></div>
          </div>
          ${biasBadge(s.bias, s.enabled)}
        </div>`;
    })
    .join("");
}

function cell(label, html, cls = "") {
  return `<td data-label="${label}" class="${cls}">${html}</td>`;
}

function pairCell(sym) {
  return `<span class="cell-pair">${coinIcon(sym)}${pairLabel(sym)}</span>`;
}

function sideBadge(side) {
  return `<span class="badge ${side === "LONG" ? "badge-ok" : "badge-danger"}">${escapeHtml(side)}</span>`;
}

function rFmt(r) {
  const n = Number(r);
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}R`;
}

function renderOpenPositions(data) {
  const positions = data.account.positions || [];
  $("open-positions-count").textContent = positions.length;
  const tbody = $("open-positions-body");
  if (positions.length === 0) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">Aucune position ouverte pour le moment.</td></tr>`;
    return;
  }
  tbody.innerHTML = positions
    .map((p) => {
      const stopTag = p.trailing_active ? " (Trail)" : p.breakeven_moved ? " (BE)" : "";
      const tp = p.take_profit !== null && p.take_profit !== undefined ? fmtPrice(p.take_profit) : "Trailing";
      return `
      <tr>
        ${cell("Paire", pairCell(p.symbol), "td-head")}
        ${cell("Sens", sideBadge(p.side))}
        ${cell("Entrée", fmtPrice(p.entry_price))}
        ${cell("Prix actuel", fmtPrice(p.mark_price))}
        ${cell("Quantité", Number(p.quantity).toFixed(5))}
        ${cell("Stop-Loss", `${fmtPrice(p.stop_loss)}${stopTag}`, "neg")}
        ${cell("Take-Profit", tp, "pos")}
        ${cell("PnL latent", `${fmtUsdt(p.unrealized_pnl, true)} (${fmtPct(p.unrealized_pnl_pct)})`, signClass(p.unrealized_pnl))}
        ${cell("Raison", `<span class="muted-small">${escapeHtml(p.entry_reason || "—")}</span>`)}
      </tr>`;
    })
    .join("");
}

function renderLiveTrades(data) {
  const trades = data.paper_trades || [];
  $("live-trades-count").textContent = trades.length;
  const tbody = $("live-trades-body");
  if (trades.length === 0) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">Aucun trade clôturé en direct pour l'instant.</td></tr>`;
    return;
  }
  tbody.innerHTML = trades
    .map(
      (t) => `
      <tr>
        ${cell("Entrée", fmtShortDate(t.entry_time))}
        ${cell("Sortie", fmtShortDate(t.exit_time))}
        ${cell("Paire", pairCell(t.symbol), "td-head")}
        ${cell("Sens", sideBadge(t.side))}
        ${cell("Prix entrée", fmtPrice(t.entry_price))}
        ${cell("Prix sortie", fmtPrice(t.exit_price))}
        ${cell("PnL Net", fmtUsdt(t.net_pnl, true), signClass(t.net_pnl))}
        ${cell("R", rFmt(t.r_multiple), signClass(t.r_multiple))}
        ${cell("Motif", `<span class="badge badge-muted">${escapeHtml(t.exit_reason)}</span>`)}
      </tr>`
    )
    .join("");
}

/* ============================ Candles ============================ */

function persistSelection() {
  if (state.selectedSymbol) localStorage.setItem(LS_SYMBOL, state.selectedSymbol);
  if (state.selectedTf) localStorage.setItem(LS_TF, state.selectedTf);
}

function syncTfButtons() {
  document.querySelectorAll("#tf-selector .tf-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tf === state.selectedTf);
  });
}

function updateChartTitle() {
  if (!state.selectedSymbol) return;
  $("chart-symbol-title").textContent = pairLabel(state.selectedSymbol);
  $("chart-coin-icon").outerHTML = coinIcon(state.selectedSymbol, "coin-lg").replace('class="coin', 'id="chart-coin-icon" class="coin');
  $("chart-tf-tag").textContent = state.selectedTf || "—";
  document.title = `${pairLabel(state.selectedSymbol)} — CryptoBot`;
}

function updateChartChange() {
  const t = state.overview && state.overview.tickers ? state.overview.tickers[state.selectedSymbol] : null;
  const el = $("chart-change");
  setChangeBadge(el, t ? t.change_pct_24h : null);
  if (el.textContent) el.title = "Variation 24h";
}

async function fetchCandles({ silent = false } = {}) {
  if (!state.selectedSymbol || !state.selectedTf) return;
  if (silent && state.candlesInFlight) return;

  const reqId = ++state.candleReqId;
  const sym = state.selectedSymbol;
  const tf = state.selectedTf;
  const key = `${sym}|${tf}`;
  const isNewView = key !== state.lastChartKey;

  state.candlesInFlight = true;
  if (!silent) {
    updateChartTitle();
    setChartLoading(true);
    progress.start();
    if (isNewView) {
      $("chart-live-price").innerHTML = skel("220px", "skel-xl");
      $("chart-change").className = "change-badge";
      $("chart-change").innerHTML = skel("54px");
      $("chart-indicators").innerHTML = Array.from({ length: 5 }).map(() => `<span class="skel skel-pill"></span>`).join("");
      renderRadarSkeleton();
    }
  }

  try {
    const resp = await fetch(`/api/candles/${encodeURIComponent(sym)}?timeframe=${tf}&limit=220`);
    if (reqId !== state.candleReqId) return;
    if (!resp.ok) {
      let detail = resp.statusText;
      try { detail = (await resp.json()).detail || detail; } catch (_) { /* ignore */ }
      if (!silent) showToast(`Impossible de charger ${pairLabel(sym)} : ${detail}`, 5000);
      return;
    }
    const data = await resp.json();
    if (reqId !== state.candleReqId) return;
    renderCandles(data, isNewView);
    state.lastChartKey = key;
  } catch (err) {
    if (reqId === state.candleReqId && !silent) showToast(`Erreur réseau lors du chargement de ${pairLabel(sym)}.`, 4500);
  } finally {
    if (!silent) progress.done();
    if (reqId === state.candleReqId) {
      state.candlesInFlight = false;
      setChartLoading(false);
    }
  }
}

function renderCandles(data, isNewView) {
  state.lastCandles = data;
  if (data.latest_stats) {
    const s = data.latest_stats;
    const htf = state.overview && state.overview.htf_status ? state.overview.htf_status[state.selectedSymbol] : null;
    $("chart-live-price").textContent = fmtPrice(s.close);
    const volOk = s.volume_ratio !== null && s.volume_ratio >= 1.0;
    const rsiTip = `Dernière bougie clôturée (${fmtShortDate(s.closed_time)} UTC) : RSI préc. ${s.prev_rsi ?? "—"} → RSI ${s.rsi ?? "—"} | En cours : ${s.live_rsi ?? "—"}`;
    const volTip = `Volume dernière bougie clôturée : ${s.volume_ratio ?? "—"}× la moyenne 20h | Bougie en cours : ${s.live_volume_ratio ?? "—"}×`;
    $("chart-indicators").innerHTML = `
      ${htfRegimeBadge(htf)}
      <span class="ind-pill">ADX ${htf ? htf.timeframe : "4h"} <strong>${htf ? htf.adx.toFixed(1) : "—"}</strong></span>
      <span class="ind-pill" title="${rsiTip}">RSI ${s.prev_rsi ?? "—"}→<strong>${s.rsi ?? "—"}</strong></span>
      <span class="ind-pill ${volOk ? "ind-pill-ok" : ""}" title="${volTip}">Vol <strong>${s.volume_ratio ?? "—"}×</strong></span>
      <span class="ind-pill">ADX ${state.selectedTf} <strong>${s.adx ?? "—"}</strong></span>
      <span class="ind-pill">Don${s.donchian_period || 80}h <strong>${s.donchian_dist_pct !== null && s.donchian_dist_pct !== undefined ? fmtPct(s.donchian_dist_pct) : "—"}</strong></span>
    `;
  } else {
    $("chart-live-price").textContent = "—";
    $("chart-indicators").innerHTML = "";
  }
  updateChartChange();
  renderSignalRadar(data.signal_radar);

  if (!state.candleSeries) return;
  const candles = data.candles || [];
  const lastClose = candles.length ? candles[candles.length - 1].close : 1;
  const precision = pricePrecision(lastClose);
  const priceFormat = { type: "price", precision, minMove: Number((1 / 10 ** precision).toFixed(precision)) };
  state.candleSeries.applyOptions({ priceFormat });
  [state.emaFastSeries, state.emaSlowSeries, state.emaTrendSeries].forEach((s) => s.applyOptions({ priceFormat }));

  state.candleSeries.setData(candles);
  state.emaFastSeries.setData(data.ema_fast || []);
  state.emaSlowSeries.setData(data.ema_slow || []);
  state.emaTrendSeries.setData(data.ema_trend || []);

  if (isNewView && candles.length) {
    const visible = window.innerWidth < 600 ? 60 : 120;
    state.liveChart.timeScale().setVisibleLogicalRange({ from: Math.max(0, candles.length - visible), to: candles.length + 2 });
  }

  // Price lines: Donchian breakout + active position levels
  state.priceLines.forEach((line) => state.candleSeries.removePriceLine(line));
  state.priceLines = [];
  if (data.latest_stats && data.latest_stats.donchian_high) {
    state.priceLines.push(
      state.candleSeries.createPriceLine({
        price: data.latest_stats.donchian_high,
        color: COLORS.donchian,
        lineWidth: 1,
        lineStyle: 2,
        title: `Donchian ${data.latest_stats.donchian_period || 80}h`,
      })
    );
  }
  const positions = (state.overview && state.overview.account.positions) || [];
  const activePos = positions.find((p) => p.symbol === state.selectedSymbol);
  if (activePos) {
    state.priceLines.push(
      state.candleSeries.createPriceLine({ price: activePos.entry_price, color: "#ffffff", lineWidth: 1, title: "Entrée" }),
      state.candleSeries.createPriceLine({ price: activePos.stop_loss, color: COLORS.neg, lineWidth: 1, lineStyle: 2, title: activePos.trailing_active ? "Trailing Stop" : "Stop-Loss" })
    );
    if (activePos.take_profit !== null && activePos.take_profit !== undefined) {
      state.priceLines.push(
        state.candleSeries.createPriceLine({ price: activePos.take_profit, color: COLORS.pos, lineWidth: 1, lineStyle: 2, title: "Take-Profit" })
      );
    }
  }
}

function renderSignalRadar(radar) {
  const box = $("signal-radar");
  if (!box) return;
  if (!radar) {
    box.innerHTML = `<div class="empty-cell">Radar indisponible.</div>`;
    $("radar-meta").textContent = "—";
    return;
  }
  const longReady = radar.long_score === radar.long_total;
  const shortReady = radar.allow_short && radar.short_score === radar.short_total;
  $("radar-meta").textContent = `${pairLabel(state.selectedSymbol)} · clôture ${fmtShortDate(radar.closed_time)} UTC`;

  const renderList = (checks, okClass) =>
    checks
      .map(
        (c) => `
        <div class="radar-item ${c.passed ? okClass : ""}">
          <span class="radar-item-label"><span class="radar-icon">${c.passed ? "✓" : ""}</span>${escapeHtml(c.label)}</span>
          <span class="radar-item-val">${escapeHtml(c.value)}</span>
        </div>`
      )
      .join("");

  const ring = (score, total, color, ready) =>
    `<div class="score-ring ${ready ? "ready" : ""}" style="--p:${total ? (score / total) * 100 : 0};--c:${color}"><span>${score}/${total}</span></div>`;

  box.innerHTML = `
    <div class="radar-col">
      <div class="radar-head">
        ${ring(radar.long_score, radar.long_total, COLORS.pos, longReady)}
        <div class="radar-title"><strong>Feu vert LONG</strong><span>${longReady ? "Toutes les conditions sont réunies" : "Conditions d'entrée longue"}</span></div>
        ${longReady ? `<span class="badge badge-ok" style="margin-left:auto">Prêt</span>` : ""}
      </div>
      <div class="radar-checks">${renderList(radar.long_checks, "ok-long")}</div>
    </div>
    <div class="radar-col ${radar.allow_short ? "" : "disabled"}">
      <div class="radar-head">
        ${ring(radar.short_score, radar.short_total, COLORS.neg, shortReady)}
        <div class="radar-title"><strong>Feu vert SHORT</strong><span>${radar.allow_short ? (shortReady ? "Toutes les conditions sont réunies" : "Conditions d'entrée courte") : "Shorts désactivés"}</span></div>
        ${shortReady ? `<span class="badge badge-danger" style="margin-left:auto">Prêt</span>` : ""}
      </div>
      <div class="radar-checks">${renderList(radar.short_checks, "ok-short")}</div>
    </div>`;
}

/* ============================ Backtests ============================ */

async function fetchBacktests() {
  const card = $("bt-equity-card");
  if (!state.backtests) card.classList.add("is-loading");
  try {
    const resp = await fetch("/api/backtests");
    if (!resp.ok) return;
    const data = await resp.json();
    state.backtests = data;
    renderBacktests(data);
  } finally {
    card.classList.remove("is-loading");
  }
}

function renderBacktests(data) {
  const summary = data.latest_summary;
  const tbody = $("bt-summary-body");

  if (!summary || !summary.symbols) {
    $("bt-meta").textContent = "Aucun backtest disponible";
    tbody.innerHTML = `<tr><td colspan="11" class="empty-cell">Lance un backtest ci-dessus pour afficher les résultats.</td></tr>`;
  } else {
    $("bt-meta").textContent = `Dernier run : ${fmtShortDate(summary.generated_at)} UTC • ${summary.days} jours (${summary.timeframe || ""})`;
    const symEntries = Object.entries(summary.symbols);
    tbody.innerHTML = symEntries
      .map(([sym, info]) => {
        const m = info.metrics || {};
        return `
        <tr>
          ${cell("Paire", pairCell(sym), "td-head")}
          ${cell("TF", info.timeframe)}
          ${cell("Trades", Math.round(m.total_trades || 0))}
          ${cell("Win Rate", `${(m.win_rate_pct || 0).toFixed(1)}%`)}
          ${cell("Rendement", fmtPct(m.total_return_pct), signClass(m.total_return_pct))}
          ${cell("PnL Net", fmtUsdt(m.net_pnl, true), signClass(m.net_pnl))}
          ${cell("Max DD", `-${(m.max_drawdown_pct || 0).toFixed(2)}%`, "neg")}
          ${cell("Profit Factor", (m.profit_factor || 0).toFixed(2))}
          ${cell("Expectancy", rFmt(m.expectancy_r || 0), signClass(m.expectancy_r))}
          ${cell("Frais", fmtUsdt(m.total_fees_usdt))}
          ${cell("Sharpe", (m.sharpe_ratio || 0).toFixed(2), signClass(m.sharpe_ratio))}
        </tr>`;
      })
      .join("");

    const filterSym = $("bt-filter-symbol");
    const prevFilter = filterSym.value;
    filterSym.innerHTML =
      `<option value="ALL">Toutes les paires</option>` + symEntries.map(([s]) => `<option value="${s}">${pairLabel(s)}</option>`).join("");
    if ([...filterSym.options].some((o) => o.value === prevFilter)) filterSym.value = prevFilter;
  }

  // Equity curve tabs
  const curves = (data.latest_equity && data.latest_equity.curves) || {};
  const curveSymbols = Object.keys(curves);
  if (!state.selectedEquitySymbol || !curves[state.selectedEquitySymbol]) {
    state.selectedEquitySymbol = curveSymbols[0] || null;
  }
  const eqTabs = $("equity-symbol-tabs");
  eqTabs.style.display = curveSymbols.length ? "" : "none";
  eqTabs.innerHTML = curveSymbols
    .map((s) => `<button class="tf-btn ${s === state.selectedEquitySymbol ? "active" : ""}" data-eqsym="${s}">${splitSymbol(s).base}</button>`)
    .join("");

  if (state.equitySeries) {
    if (state.selectedEquitySymbol && curves[state.selectedEquitySymbol]) {
      const pts = curves[state.selectedEquitySymbol].map((p) => ({ time: p.time, value: p.equity }));
      state.equitySeries.setData(pts);
      state.equityChart.timeScale().fitContent();
    } else {
      state.equitySeries.setData([]);
    }
  }

  // History table
  const histBody = $("bt-history-body");
  const hist = data.history || [];
  if (hist.length === 0) {
    histBody.innerHTML = `<tr><td colspan="7" class="empty-cell">Aucun historique enregistré.</td></tr>`;
  } else {
    histBody.innerHTML = hist
      .map(
        (h) => `
        <tr>
          ${cell("Date (UTC)", fmtShortDate(h.generated_at), "td-head")}
          ${cell("Période", `${h.days} j`)}
          ${cell("TF", h.timeframe)}
          ${cell("Paires", `<span style="white-space:normal">${(h.symbols || []).map((s) => splitSymbol(s).base).join(", ")}</span>`)}
          ${cell("Total Trades", h.total_trades)}
          ${cell("Rendement moyen", fmtPct(h.avg_return_pct), signClass(h.avg_return_pct))}
          ${cell("PnL Net cumulé", fmtUsdt(h.total_net_pnl, true), signClass(h.total_net_pnl))}
        </tr>`
      )
      .join("");
  }

  renderBacktestTrades();
}

function renderBacktestTrades() {
  const trades = (state.backtests && state.backtests.latest_trades) || [];
  const symFilter = $("bt-filter-symbol").value;
  const reasonFilter = $("bt-filter-reason").value;

  const filtered = trades.filter((t) => {
    if (symFilter !== "ALL" && t.symbol !== symFilter) return false;
    if (reasonFilter !== "ALL" && t.exit_reason !== reasonFilter) return false;
    return true;
  });

  const tbody = $("bt-trades-body");
  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-cell">Aucun trade ne correspond au filtre.</td></tr>`;
    return;
  }
  tbody.innerHTML = filtered
    .slice(0, 150)
    .map(
      (t) => `
      <tr>
        ${cell("Entrée", fmtShortDate(t.entry_time))}
        ${cell("Sortie", fmtShortDate(t.exit_time))}
        ${cell("Paire", pairCell(t.symbol), "td-head")}
        ${cell("Sens", sideBadge(t.side))}
        ${cell("Prix entrée", fmtPrice(t.entry_price))}
        ${cell("Prix sortie", fmtPrice(t.exit_price))}
        ${cell("Frais", fmtUsdt(t.fees))}
        ${cell("PnL Net", fmtUsdt(t.net_pnl, true), signClass(t.net_pnl))}
        ${cell("R", rFmt(t.r_multiple), signClass(t.r_multiple))}
        ${cell("Motif", `<span class="badge badge-muted">${escapeHtml(t.exit_reason)}</span>`)}
      </tr>`
    )
    .join("");
}

/* ============================ Events ============================ */

function bindEvents() {
  // Tabs
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      $(`tab-${tab.dataset.tab}`).classList.add("active");
      if (tab.dataset.tab === "backtests") fetchBacktests().catch(() => {});
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  });

  // Symbol selection (ticker cards + setups list) — event delegation
  $("ticker-grid").addEventListener("click", (e) => {
    const card = e.target.closest(".ticker-card[data-symbol]");
    if (card) selectSymbol(card.dataset.symbol);
  });
  $("setups-symbols-list").addEventListener("click", (e) => {
    const row = e.target.closest(".setup-row[data-symbol]");
    if (!row) return;
    selectSymbol(row.dataset.symbol);
    $("chart-card").scrollIntoView({ behavior: "smooth", block: "start" });
  });

  // Timeframe selector
  document.querySelectorAll("#tf-selector .tf-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.dataset.tf === state.selectedTf) return;
      state.selectedTf = btn.dataset.tf;
      persistSelection();
      syncTfButtons();
      fetchCandles();
    });
  });

  // Equity curve symbol tabs
  $("equity-symbol-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-eqsym]");
    if (!btn) return;
    state.selectedEquitySymbol = btn.dataset.eqsym;
    renderBacktests(state.backtests);
  });

  // Controls
  $("btn-step-once").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBusy(btn, true);
    progress.start();
    try {
      const r = await fetch("/api/paper/step", { method: "POST" });
      const res = await r.json();
      const msg = res.events && res.events.length ? res.events.join(" | ") : `Cycle OK — Equity : ${fmtUsdt(res.equity)}`;
      showToast(msg, 4500);
      await fetchOverview();
      await fetchCandles({ silent: true });
    } catch (_) {
      showToast("Erreur lors du cycle de vérification.", 4000);
    } finally {
      progress.done();
      setBusy(btn, false);
    }
  });

  $("btn-toggle-runner").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBusy(btn, true);
    progress.start();
    try {
      const r = await fetch("/api/paper/toggle-runner", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ poll_seconds: 30 }),
      });
      if (!r.ok) {
        showToast("Erreur lors du changement d'état du bot.", 4000);
        return;
      }
      const res = await r.json();
      showToast(res.running ? "Bot paper trading démarré (poll 30s)." : "Bot paper trading arrêté.");
      setBusy(btn, false);
      await fetchOverview();
    } catch (_) {
      showToast("Erreur réseau.", 4000);
    } finally {
      progress.done();
      setBusy(btn, false);
    }
  });

  $("btn-test-telegram").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBusy(btn, true);
    try {
      const r = await fetch("/api/notifications/test", { method: "POST" });
      const res = await r.json();
      showToast(r.ok ? "Message de test envoyé sur Telegram !" : res.detail || "Erreur Telegram", 4500);
    } catch (_) {
      showToast("Erreur réseau.", 4000);
    } finally {
      setBusy(btn, false);
    }
  });

  $("btn-toggle-trading").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setBusy(btn, true);
    try {
      const r = await fetch("/api/setups/toggle-trading", { method: "POST" });
      const res = await r.json();
      showToast(res.trading_enabled ? "Trading réactivé dans daily_setups.json." : "Trading mis en pause globale.");
      await fetchOverview();
    } catch (_) {
      showToast("Erreur réseau.", 4000);
    } finally {
      setBusy(btn, false);
    }
  });

  $("bt-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btn-run-bt");
    const cards = [$("bt-summary-card"), $("bt-equity-card")];
    setBusy(btn, true);
    setBtnLabel(btn, "Calcul en cours…");
    cards.forEach((c) => c.classList.add("is-loading"));
    progress.start();
    try {
      const resp = await fetch("/api/backtests/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          days: Number($("bt-days").value),
          timeframe: $("bt-tf").value,
          allow_short: $("bt-allow-short").checked,
          ignore_setups: $("bt-ignore-setups").checked,
        }),
      });
      if (!resp.ok) {
        let detail = resp.statusText;
        try { detail = (await resp.json()).detail || detail; } catch (_) { /* ignore */ }
        showToast(`Erreur : ${detail}`, 5000);
      } else {
        const data = await resp.json();
        state.backtests = data;
        renderBacktests(data);
        showToast("Backtest terminé !");
      }
    } catch (_) {
      showToast("Erreur réseau pendant le backtest.", 5000);
    } finally {
      progress.done();
      cards.forEach((c) => c.classList.remove("is-loading"));
      setBusy(btn, false);
      setBtnLabel(btn, "Lancer le backtest");
    }
  });

  $("bt-filter-symbol").addEventListener("change", renderBacktestTrades);
  $("bt-filter-reason").addEventListener("change", renderBacktestTrades);
}

/* ============================ Bootstrap ============================ */

async function bootstrap() {
  initLiveChart();
  initEquityChart();
  bindEvents();
  renderLiveSkeletons();
  renderBacktestSkeletons();
  syncTfButtons();
  updateChartTitle();
  setChartLoading(true);

  // Start everything in parallel: candles can start immediately if the last
  // selection is remembered, sparklines are purely decorative.
  const candlesP = state.selectedSymbol && state.selectedTf ? fetchCandles() : null;
  fetchSparklines();

  let symbolChanged = false;
  try {
    ({ symbolChanged } = await fetchOverview({ silent: false }));
  } catch (err) {
    console.error(err);
    showToast("Impossible de charger les données du dashboard. Nouvel essai automatique…", 5000);
  }
  if (!candlesP || symbolChanged) await fetchCandles();
  else await candlesP;

  fetchBacktests().catch(() => {});

  setInterval(() => {
    fetchOverview()
      .then((res) => { if (res && res.symbolChanged) fetchCandles(); })
      .catch(() => {});
  }, 10_000);
  setInterval(() => fetchCandles({ silent: true }).catch(() => {}), 30_000);
  setInterval(() => fetchSparklines(), 120_000);
}

bootstrap().catch((err) => {
  console.error(err);
  showToast("Erreur d'initialisation du dashboard.");
});
