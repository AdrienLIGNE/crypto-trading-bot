const state = {
  selectedSymbol: null,
  selectedTf: "15m",
  overview: null,
  backtests: null,
  selectedEquitySymbol: null,
  liveChart: null,
  candleSeries: null,
  emaFastSeries: null,
  emaSlowSeries: null,
  emaTrendSeries: null,
  priceLines: [],
  equityChart: null,
  equitySeries: null,
};

function showToast(msg, duration = 3200) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add("hidden"), duration);
}

function fmtPrice(val) {
  if (val === null || val === undefined || isNaN(val)) return "—";
  const n = Number(val);
  if (n >= 1000) return n.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (n >= 10) return n.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
  return n.toLocaleString("fr-FR", { minimumFractionDigits: 4, maximumFractionDigits: 6 });
}

function fmtUsdt(val, signed = false) {
  if (val === null || val === undefined || isNaN(val)) return "—";
  const n = Number(val);
  const sign = signed && n > 0 ? "+" : "";
  return `${sign}${n.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT`;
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

function biasBadge(bias, enabled) {
  if (!enabled || bias === "flat") return `<span class="badge badge-muted">FLAT</span>`;
  if (bias === "long_only") return `<span class="badge badge-ok">LONG ONLY</span>`;
  if (bias === "short_only") return `<span class="badge badge-danger">SHORT ONLY</span>`;
  return `<span class="badge badge-info">LONG + SHORT</span>`;
}

function initLiveChart() {
  const container = document.getElementById("live-chart");
  if (!window.LightweightCharts) {
    container.innerHTML = `<div class="empty-cell">Bibliothèque graphique indisponible (vérifier la connexion internet).</div>`;
    return;
  }
  const chart = LightweightCharts.createChart(container, {
    layout: { background: { color: "#121826" }, textColor: "#8ea0bc" },
    grid: { vertLines: { color: "#1c2538" }, horzLines: { color: "#1c2538" } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#233047" },
    rightPriceScale: { borderColor: "#233047" },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
  });
  state.liveChart = chart;
  state.candleSeries = chart.addCandlestickSeries({
    upColor: "#10b981",
    downColor: "#ef4444",
    borderVisible: false,
    wickUpColor: "#10b981",
    wickDownColor: "#ef4444",
  });
  state.emaFastSeries = chart.addLineSeries({ color: "#f59e0b", lineWidth: 1.5, priceLineVisible: false });
  state.emaSlowSeries = chart.addLineSeries({ color: "#3b82f6", lineWidth: 1.5, priceLineVisible: false });
  state.emaTrendSeries = chart.addLineSeries({ color: "#a855f7", lineWidth: 1.8, priceLineVisible: false });

  new ResizeObserver(() => {
    if (container.clientWidth > 0) {
      chart.applyOptions({ width: container.clientWidth, height: container.clientHeight });
    }
  }).observe(container);
}

function initEquityChart() {
  const container = document.getElementById("equity-chart");
  if (!window.LightweightCharts) {
    container.innerHTML = `<div class="empty-cell">Bibliothèque graphique indisponible.</div>`;
    return;
  }
  const chart = LightweightCharts.createChart(container, {
    layout: { background: { color: "#121826" }, textColor: "#8ea0bc" },
    grid: { vertLines: { color: "#1c2538" }, horzLines: { color: "#1c2538" } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#233047" },
    rightPriceScale: { borderColor: "#233047" },
  });
  state.equityChart = chart;
  state.equitySeries = chart.addAreaSeries({
    lineColor: "#3b82f6",
    topColor: "rgba(59, 130, 246, 0.35)",
    bottomColor: "rgba(59, 130, 246, 0.02)",
    lineWidth: 2,
  });
  new ResizeObserver(() => {
    if (container.clientWidth > 0) {
      chart.applyOptions({ width: container.clientWidth, height: container.clientHeight });
    }
  }).observe(container);
}

async function fetchOverview() {
  const resp = await fetch("/api/overview");
  if (!resp.ok) throw new Error("Erreur API /api/overview");
  const data = await resp.json();
  state.overview = data;

  if (!state.selectedSymbol && data.config.symbols.length > 0) {
    state.selectedSymbol = data.config.symbols[0];
    state.selectedTf = data.config.timeframe || "15m";
    syncTfButtons();
  }

  renderHeader(data);
  renderTickers(data);
  renderPortfolio(data);
  renderSetups(data);
  renderOpenPositions(data);
  renderLiveTrades(data);
}

function renderHeader(data) {
  const modeBadge = document.getElementById("mode-badge");
  const isLive = data.mode === "live";
  modeBadge.textContent = isLive ? "LIVE TRADING" : "PAPER TRADING";
  modeBadge.className = `badge ${isLive ? "badge-live" : "badge-paper"}`;
  document.getElementById("portfolio-mode-label").textContent = isLive ? "Réel" : "Paper";

  const tradingEnabled = data.daily_setups.trading_enabled;
  const tradingBadge = document.getElementById("trading-state-badge");
  tradingBadge.textContent = tradingEnabled ? "TRADING ACTIF" : "TRADING EN PAUSE";
  tradingBadge.className = `badge ${tradingEnabled ? "badge-ok" : "badge-danger"}`;

  const btnPause = document.getElementById("btn-toggle-trading");
  btnPause.textContent = tradingEnabled ? "Pause trading" : "Reprendre trading";

  const running = data.bot_runner.running;
  const runnerBadge = document.getElementById("runner-badge");
  runnerBadge.textContent = running ? `BOT ACTIF (${data.bot_runner.poll_seconds}s)` : "BOT ARRÊTÉ";
  runnerBadge.className = `badge ${running ? "badge-info" : "badge-muted"}`;

  const btnRunner = document.getElementById("btn-toggle-runner");
  btnRunner.textContent = running ? "Arrêter le bot" : "Démarrer le bot";
  btnRunner.className = `btn ${running ? "btn-danger" : "btn-primary"}`;

  const tgBadge = document.getElementById("telegram-badge");
  const tgOn = Boolean(data.telegram_configured);
  tgBadge.textContent = tgOn ? "TELEGRAM OK" : "TELEGRAM OFF";
  tgBadge.className = `badge ${tgOn ? "badge-ok" : "badge-muted"}`;

  document.getElementById("last-sync").textContent = `MàJ ${new Date().toLocaleTimeString("fr-FR")}`;
}

function htfRegimeBadge(htf) {
  if (!htf) return `<span class="badge badge-muted">4h —</span>`;
  const tf = htf.timeframe || "4h";
  const ema200Txt = htf.ema_trend ? ` | EMA200 ${fmtPrice(htf.ema_trend)}` : "";
  const tip = `${tf}: Close ${fmtPrice(htf.close)} | EMA20 ${fmtPrice(htf.ema_fast)} | EMA50 ${fmtPrice(htf.ema_slow)}${ema200Txt} | ADX ${htf.adx}`;
  if (htf.regime === "BULL") {
    const cls = htf.long_ready ? "badge-ok" : "badge-info";
    return `<span class="badge ${cls}" title="${tip}">${tf} BULL${htf.long_ready ? " ✓" : ""}</span>`;
  }
  if (htf.regime === "BEAR") {
    const cls = htf.short_ready ? "badge-danger" : "badge-paper";
    return `<span class="badge ${cls}" title="${tip}">${tf} BEAR${htf.short_ready ? " ✓" : ""}</span>`;
  }
  return `<span class="badge badge-muted" title="${tip}">${tf} NEUTRE</span>`;
}

function renderTickers(data) {
  const grid = document.getElementById("ticker-grid");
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
      const adxCls = htf
        ? htf.long_ready
          ? "htf-adx-ready"
          : htf.short_ready
          ? "htf-adx-short-ready"
          : ""
        : "";
      const adxLabel = htf ? `ADX ${htf.timeframe}: ${htf.adx.toFixed(1)}` : "ADX 4h: —";
      return `
        <div class="ticker-card ${selected}" data-symbol="${sym}">
          <div class="ticker-top">
            <span class="ticker-symbol">${sym}</span>
            <span class="${signClass(change)}">${change !== null ? fmtPct(change) : "—"}</span>
          </div>
          <div class="ticker-price">${t ? `${fmtPrice(t.price)} $` : "Chargement…"}</div>
          <div class="ticker-sub">
            <span>24h: ${t ? `${fmtPrice(t.low_24h)} – ${fmtPrice(t.high_24h)}` : "—"}</span>
            ${biasBadge(stp.bias, stp.enabled)}
          </div>
          <div class="ticker-htf">
            ${htfRegimeBadge(htf)}
            <span class="${adxCls}" title="Seuil Long >= ${htf ? htf.adx_min_long : 20} | Seuil Short >= ${htf ? htf.adx_min_short : 25}">${adxLabel}</span>
          </div>
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll(".ticker-card").forEach((card) => {
    card.addEventListener("click", () => {
      state.selectedSymbol = card.dataset.symbol;
      renderTickers(state.overview);
      fetchCandles();
    });
  });
}

function renderPortfolio(data) {
  const acc = data.account;
  document.getElementById("kpi-equity").textContent = fmtUsdt(acc.equity);
  document.getElementById("kpi-cash").textContent = fmtUsdt(acc.cash);

  const unrealEl = document.getElementById("kpi-unrealized");
  unrealEl.textContent = fmtUsdt(acc.unrealized_pnl, true);
  unrealEl.className = `kpi-value ${signClass(acc.unrealized_pnl)}`;

  const dailyEl = document.getElementById("kpi-daily-pnl");
  dailyEl.textContent = fmtUsdt(acc.realized_pnl_today, true);
  dailyEl.className = `kpi-value ${signClass(acc.realized_pnl_today)}`;

  document.getElementById("kpi-daily-trades").textContent = `${acc.trades_opened_today} / ${data.config.risk.max_trades_per_day}`;
  document.getElementById("kpi-live-wr").textContent = acc.closed_trades_count > 0 ? `${acc.win_rate_pct}% (${acc.closed_trades_count})` : "—";

  const retBadge = document.getElementById("portfolio-return");
  retBadge.textContent = fmtPct(acc.total_return_pct);
  retBadge.className = `badge ${acc.total_return_pct >= 0 ? "badge-ok" : "badge-danger"}`;
}

function renderSetups(data) {
  const ds = data.daily_setups;
  document.getElementById("setups-updated-by").textContent = `${ds.updated_by || "—"} • ${fmtShortDate(ds.updated_at)}`;
  document.getElementById("setups-notes").textContent = ds.session_notes || "Aucune note de session.";

  const list = document.getElementById("setups-symbols-list");
  const symbols = data.config.symbols || [];
  list.innerHTML = symbols
    .map((sym) => {
      const s = (ds.symbols && ds.symbols[sym]) || { enabled: true, bias: "long_only", risk_multiplier: 1.0, notes: "" };
      return `
        <div class="setup-row">
          <div>
            <strong>${sym}</strong>
            <span class="muted-small"> • risque ×${(s.risk_multiplier * ds.global_risk_multiplier).toFixed(2)}</span>
          </div>
          ${biasBadge(s.bias, s.enabled)}
        </div>
      `;
    })
    .join("");
}

function renderOpenPositions(data) {
  const positions = data.account.positions || [];
  document.getElementById("open-positions-count").textContent = positions.length;
  const tbody = document.getElementById("open-positions-body");
  if (positions.length === 0) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">Aucune position ouverte pour le moment.</td></tr>`;
    return;
  }
  tbody.innerHTML = positions
    .map(
      (p) => `
      <tr>
        <td><strong>${p.symbol}</strong></td>
        <td><span class="badge ${p.side === "LONG" ? "badge-ok" : "badge-danger"}">${p.side}</span></td>
        <td>${fmtPrice(p.entry_price)}</td>
        <td>${fmtPrice(p.mark_price)}</td>
        <td>${Number(p.quantity).toFixed(5)}</td>
        <td class="neg">${fmtPrice(p.stop_loss)} ${p.trailing_active ? "(Trail)" : p.breakeven_moved ? "(BE)" : ""}</td>
        <td class="pos">${p.take_profit !== null && p.take_profit !== undefined ? fmtPrice(p.take_profit) : "Trailing"}</td>
        <td class="${signClass(p.unrealized_pnl)}">${fmtUsdt(p.unrealized_pnl, true)} (${fmtPct(p.unrealized_pnl_pct)})</td>
        <td class="muted-small">${p.entry_reason || "—"}</td>
      </tr>
    `
    )
    .join("");
}

function renderLiveTrades(data) {
  const trades = data.paper_trades || [];
  document.getElementById("live-trades-count").textContent = trades.length;
  const tbody = document.getElementById("live-trades-body");
  if (trades.length === 0) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">Aucun trade clôturé en direct pour l'instant.</td></tr>`;
    return;
  }
  tbody.innerHTML = trades
    .map(
      (t) => `
      <tr>
        <td>${fmtShortDate(t.entry_time)}</td>
        <td>${fmtShortDate(t.exit_time)}</td>
        <td><strong>${t.symbol}</strong></td>
        <td>${t.side}</td>
        <td>${fmtPrice(t.entry_price)}</td>
        <td>${fmtPrice(t.exit_price)}</td>
        <td class="${signClass(t.net_pnl)}">${fmtUsdt(t.net_pnl, true)}</td>
        <td class="${signClass(t.r_multiple)}">${Number(t.r_multiple) > 0 ? "+" : ""}${Number(t.r_multiple).toFixed(2)}R</td>
        <td><span class="badge badge-muted">${t.exit_reason}</span></td>
      </tr>
    `
    )
    .join("");
}

function syncTfButtons() {
  document.querySelectorAll("#tf-selector .tf-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tf === state.selectedTf);
  });
}

async function fetchCandles() {
  if (!state.selectedSymbol) return;
  document.getElementById("chart-symbol-title").textContent = `${state.selectedSymbol} (${state.selectedTf})`;

  const resp = await fetch(`/api/candles/${state.selectedSymbol}?timeframe=${state.selectedTf}&limit=220`);
  if (!resp.ok) return;
  const data = await resp.json();

  if (data.latest_stats) {
    const s = data.latest_stats;
    const htf = state.overview && state.overview.htf_status ? state.overview.htf_status[state.selectedSymbol] : null;
    document.getElementById("chart-live-price").textContent = `${fmtPrice(s.close)} $`;
    const volOk = s.volume_ratio !== null && s.volume_ratio >= 1.0;
    const rsiTip = `Dernière bougie clôturée (${fmtShortDate(s.closed_time)} UTC) : RSI préc. ${s.prev_rsi ?? "—"} → RSI ${s.rsi ?? "—"} | En cours : ${s.live_rsi ?? "—"}`;
    const volTip = `Volume dernière bougie clôturée : ${s.volume_ratio ?? "—"}× la moyenne 20h | Bougie en cours : ${s.live_volume_ratio ?? "—"}×`;
    document.getElementById("chart-indicators").innerHTML = `
      ${htfRegimeBadge(htf)}
      <span class="ind-pill">ADX ${htf ? htf.timeframe : "4h"}: ${htf ? htf.adx.toFixed(1) : "—"}</span>
      <span class="ind-pill" title="${rsiTip}">RSI(clôt.) ${s.prev_rsi ?? "—"}→<strong>${s.rsi ?? "—"}</strong></span>
      <span class="ind-pill ${volOk ? "ind-pill-ok" : ""}" title="${volTip}">Vol(clôt.) <strong>${s.volume_ratio ?? "—"}×</strong></span>
      <span class="ind-pill">ADX ${state.selectedTf}: ${s.adx ?? "—"}</span>
      <span class="ind-pill">Don${s.donchian_period || 80}h: ${s.donchian_dist_pct !== null && s.donchian_dist_pct !== undefined ? fmtPct(s.donchian_dist_pct) : "—"}</span>
    `;
  }

  renderSignalRadar(data.signal_radar);

  if (!state.candleSeries) return;
  state.candleSeries.setData(data.candles);
  state.emaFastSeries.setData(data.ema_fast);
  state.emaSlowSeries.setData(data.ema_slow);
  state.emaTrendSeries.setData(data.ema_trend);

  // Clear old price lines and draw Donchian 80h breakout line + active position lines
  state.priceLines.forEach((line) => state.candleSeries.removePriceLine(line));
  state.priceLines = [];
  if (data.latest_stats && data.latest_stats.donchian_high) {
    state.priceLines.push(
      state.candleSeries.createPriceLine({
        price: data.latest_stats.donchian_high,
        color: "#06b6d4",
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
      state.candleSeries.createPriceLine({ price: activePos.entry_price, color: "#3b82f6", lineWidth: 1, title: "Entrée" }),
      state.candleSeries.createPriceLine({ price: activePos.stop_loss, color: "#ef4444", lineWidth: 1, lineStyle: 2, title: activePos.trailing_active ? "Trailing Stop" : "Stop-Loss" })
    );
    if (activePos.take_profit !== null && activePos.take_profit !== undefined) {
      state.priceLines.push(
        state.candleSeries.createPriceLine({ price: activePos.take_profit, color: "#10b981", lineWidth: 1, lineStyle: 2, title: "Take-Profit" })
      );
    }
  }
}

function renderSignalRadar(radar) {
  const box = document.getElementById("signal-radar");
  if (!box || !radar) return;
  const longReady = radar.long_score === radar.long_total;
  const shortReady = radar.allow_short && radar.short_score === radar.short_total;

  const renderList = (checks, okClass) =>
    checks
      .map(
        (c) => `
        <div class="radar-item ${c.passed ? okClass : ""}">
          <span>${c.passed ? "✓" : "•"} ${c.label}</span>
          <span class="radar-item-val">${c.value}</span>
        </div>
      `
      )
      .join("");

  box.innerHTML = `
    <div class="radar-col">
      <div class="radar-head">
        <span>Feu vert LONG (clôture ${fmtShortDate(radar.closed_time)} UTC)</span>
        <span class="badge ${longReady ? "badge-ok" : "badge-muted"}">${radar.long_score} / ${radar.long_total}${longReady ? " PRÊT" : ""}</span>
      </div>
      <div class="radar-checks">${renderList(radar.long_checks, "ok-long")}</div>
    </div>
    <div class="radar-col">
      <div class="radar-head">
        <span>Feu vert SHORT ${radar.allow_short ? "" : "(désactivé)"}</span>
        <span class="badge ${shortReady ? "badge-danger" : "badge-muted"}">${radar.short_score} / ${radar.short_total}${shortReady ? " PRÊT" : ""}</span>
      </div>
      <div class="radar-checks">${renderList(radar.short_checks, "ok-short")}</div>
    </div>
  `;
}

async function fetchBacktests() {
  const resp = await fetch("/api/backtests");
  if (!resp.ok) return;
  const data = await resp.json();
  state.backtests = data;
  renderBacktests(data);
}

function renderBacktests(data) {
  const summary = data.latest_summary;
  const tbody = document.getElementById("bt-summary-body");

  if (!summary || !summary.symbols) {
    document.getElementById("bt-meta").textContent = "Aucun backtest disponible";
    tbody.innerHTML = `<tr><td colspan="11" class="empty-cell">Lance un backtest ci-dessus pour afficher les résultats.</td></tr>`;
    return;
  }

  document.getElementById("bt-meta").textContent = `Dernier run : ${fmtShortDate(summary.generated_at)} UTC • ${summary.days} jours (${summary.timeframe || ""})`;

  const symEntries = Object.entries(summary.symbols);
  tbody.innerHTML = symEntries
    .map(([sym, info]) => {
      const m = info.metrics || {};
      return `
        <tr>
          <td><strong>${sym}</strong></td>
          <td>${info.timeframe}</td>
          <td>${Math.round(m.total_trades || 0)}</td>
          <td>${(m.win_rate_pct || 0).toFixed(1)}%</td>
          <td class="${signClass(m.total_return_pct)}">${fmtPct(m.total_return_pct)}</td>
          <td class="${signClass(m.net_pnl)}">${fmtUsdt(m.net_pnl, true)}</td>
          <td class="neg">-${(m.max_drawdown_pct || 0).toFixed(2)}%</td>
          <td>${(m.profit_factor || 0).toFixed(2)}</td>
          <td class="${signClass(m.expectancy_r)}">${(m.expectancy_r || 0) > 0 ? "+" : ""}${(m.expectancy_r || 0).toFixed(2)}R</td>
          <td>${fmtUsdt(m.total_fees_usdt)}</td>
          <td class="${signClass(m.sharpe_ratio)}">${(m.sharpe_ratio || 0).toFixed(2)}</td>
        </tr>
      `;
    })
    .join("");

  // Populate symbol filter
  const filterSym = document.getElementById("bt-filter-symbol");
  const prevFilter = filterSym.value;
  filterSym.innerHTML = `<option value="ALL">Toutes les paires</option>` + symEntries.map(([s]) => `<option value="${s}">${s}</option>`).join("");
  if ([...filterSym.options].some((o) => o.value === prevFilter)) filterSym.value = prevFilter;

  // Equity curve tabs
  const curves = (data.latest_equity && data.latest_equity.curves) || {};
  const curveSymbols = Object.keys(curves);
  if (!state.selectedEquitySymbol || !curves[state.selectedEquitySymbol]) {
    state.selectedEquitySymbol = curveSymbols[0] || null;
  }
  const eqTabs = document.getElementById("equity-symbol-tabs");
  eqTabs.innerHTML = curveSymbols
    .map((s) => `<button class="tf-btn ${s === state.selectedEquitySymbol ? "active" : ""}" data-eqsym="${s}">${s}</button>`)
    .join("");
  eqTabs.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedEquitySymbol = btn.dataset.eqsym;
      renderBacktests(state.backtests);
    });
  });

  if (state.equitySeries && state.selectedEquitySymbol && curves[state.selectedEquitySymbol]) {
    const pts = curves[state.selectedEquitySymbol].map((p) => ({ time: p.time, value: p.equity }));
    state.equitySeries.setData(pts);
    state.equityChart.timeScale().fitContent();
  }

  // History table
  const histBody = document.getElementById("bt-history-body");
  const hist = data.history || [];
  if (hist.length === 0) {
    histBody.innerHTML = `<tr><td colspan="7" class="empty-cell">Aucun historique enregistré.</td></tr>`;
  } else {
    histBody.innerHTML = hist
      .map(
        (h) => `
        <tr>
          <td>${fmtShortDate(h.generated_at)}</td>
          <td>${h.days} j</td>
          <td>${h.timeframe}</td>
          <td>${(h.symbols || []).join(", ")}</td>
          <td>${h.total_trades}</td>
          <td class="${signClass(h.avg_return_pct)}">${fmtPct(h.avg_return_pct)}</td>
          <td class="${signClass(h.total_net_pnl)}">${fmtUsdt(h.total_net_pnl, true)}</td>
        </tr>
      `
      )
      .join("");
  }

  renderBacktestTrades();
}

function renderBacktestTrades() {
  const trades = (state.backtests && state.backtests.latest_trades) || [];
  const symFilter = document.getElementById("bt-filter-symbol").value;
  const reasonFilter = document.getElementById("bt-filter-reason").value;

  const filtered = trades.filter((t) => {
    if (symFilter !== "ALL" && t.symbol !== symFilter) return false;
    if (reasonFilter !== "ALL" && t.exit_reason !== reasonFilter) return false;
    return true;
  });

  const tbody = document.getElementById("bt-trades-body");
  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-cell">Aucun trade ne correspond au filtre.</td></tr>`;
    return;
  }
  tbody.innerHTML = filtered
    .slice(0, 150)
    .map(
      (t) => `
      <tr>
        <td>${fmtShortDate(t.entry_time)}</td>
        <td>${fmtShortDate(t.exit_time)}</td>
        <td><strong>${t.symbol}</strong></td>
        <td>${t.side}</td>
        <td>${fmtPrice(t.entry_price)}</td>
        <td>${fmtPrice(t.exit_price)}</td>
        <td>${fmtUsdt(t.fees)}</td>
        <td class="${signClass(t.net_pnl)}">${fmtUsdt(t.net_pnl, true)}</td>
        <td class="${signClass(t.r_multiple)}">${Number(t.r_multiple) > 0 ? "+" : ""}${Number(t.r_multiple).toFixed(2)}R</td>
        <td><span class="badge badge-muted">${t.exit_reason}</span></td>
      </tr>
    `
    )
    .join("");
}

function bindEvents() {
  // Tabs
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      document.getElementById(`tab-${tab.dataset.tab}`).classList.add("active");
      if (tab.dataset.tab === "backtests") {
        fetchBacktests();
      }
    });
  });

  // Timeframe selector
  document.querySelectorAll("#tf-selector .tf-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedTf = btn.dataset.tf;
      syncTfButtons();
      fetchCandles();
    });
  });

  // Controls
  document.getElementById("btn-step-once").addEventListener("click", async () => {
    showToast("Exécution d'un cycle de vérification…");
    const r = await fetch("/api/paper/step", { method: "POST" });
    const res = await r.json();
    const msg = res.events && res.events.length ? res.events.join(" | ") : `Cycle OK — Equity: ${fmtUsdt(res.equity)}`;
    showToast(msg, 4500);
    await fetchOverview();
    await fetchCandles();
  });

  document.getElementById("btn-toggle-runner").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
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
      await fetchOverview();
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btn-test-telegram").addEventListener("click", async () => {
    showToast("Envoi d'un message de test Telegram…");
    const r = await fetch("/api/notifications/test", { method: "POST" });
    const res = await r.json();
    if (!r.ok) {
      showToast(res.detail || "Erreur Telegram", 4500);
    } else {
      showToast("Message de test envoyé sur Telegram !");
    }
  });

  document.getElementById("btn-toggle-trading").addEventListener("click", async () => {
    const r = await fetch("/api/setups/toggle-trading", { method: "POST" });
    const res = await r.json();
    showToast(res.trading_enabled ? "Trading réactivé dans daily_setups.json." : "Trading mis en pause globale.");
    await fetchOverview();
  });

  document.getElementById("bt-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("btn-run-bt");
    btn.disabled = true;
    btn.textContent = "Calcul en cours…";
    showToast("Lancement du backtest…");
    try {
      const resp = await fetch("/api/backtests/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          days: Number(document.getElementById("bt-days").value),
          timeframe: document.getElementById("bt-tf").value,
          allow_short: document.getElementById("bt-allow-short").checked,
          ignore_setups: document.getElementById("bt-ignore-setups").checked,
        }),
      });
      if (!resp.ok) {
        const err = await resp.json();
        showToast(`Erreur: ${err.detail || resp.statusText}`, 5000);
      } else {
        const data = await resp.json();
        state.backtests = data;
        renderBacktests(data);
        showToast("Backtest terminé !");
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Lancer le backtest";
    }
  });

  document.getElementById("bt-filter-symbol").addEventListener("change", renderBacktestTrades);
  document.getElementById("bt-filter-reason").addEventListener("change", renderBacktestTrades);
}

async function bootstrap() {
  initLiveChart();
  initEquityChart();
  bindEvents();

  await fetchOverview();
  await fetchCandles();
  await fetchBacktests();

  setInterval(() => fetchOverview().catch(() => {}), 10_000);
  setInterval(() => fetchCandles().catch(() => {}), 30_000);
}

bootstrap().catch((err) => {
  console.error(err);
  showToast("Erreur d'initialisation du dashboard.");
});
