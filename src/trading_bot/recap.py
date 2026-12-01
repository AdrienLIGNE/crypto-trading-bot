from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List

import pandas as pd

from trading_bot.models import BacktestResult, Trade


def save_trades_csv(trades: Iterable[Trade], path: str | Path) -> Path:
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [t.to_dict() for t in trades]
    fieldnames = [
        "symbol",
        "side",
        "entry_time",
        "exit_time",
        "entry_price",
        "exit_price",
        "quantity",
        "gross_pnl",
        "fees",
        "net_pnl",
        "r_multiple",
        "exit_reason",
        "entry_reason",
        "setup_notes",
    ]
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return out_path


def _downsample_equity(curve: list, max_points: int = 400) -> list[dict]:
    if not curve:
        return []
    step = max(1, len(curve) // max_points)
    sampled = curve[::step]
    if sampled[-1] != curve[-1]:
        sampled.append(curve[-1])
    return [
        {"time": int(ts.timestamp()), "timestamp": ts.isoformat(), "equity": round(eq, 2)}
        for ts, eq in sampled
    ]


def generate_backtest_recap(
    results: List[BacktestResult],
    days: int,
    logs_dir: str | Path = "logs",
) -> tuple[Path, Path]:
    """Write Markdown, JSON summary, equity curves, and run history into logs_dir."""
    logs_path = Path(logs_dir)
    logs_path.mkdir(parents=True, exist_ok=True)

    all_trades: List[Trade] = []
    for res in results:
        all_trades.extend(res.trades)
    all_trades.sort(key=lambda t: t.entry_time)

    save_trades_csv(all_trades, logs_path / "backtest_trades.csv")

    generated_at = datetime.now(timezone.utc).isoformat()
    summary_payload = {
        "generated_at": generated_at,
        "days": days,
        "timeframe": results[0].timeframe if results else "15m",
        "symbols": {
            res.symbol: {
                "timeframe": res.timeframe,
                "initial_capital": res.initial_capital,
                "final_equity": round(res.final_equity, 2),
                "metrics": res.metrics,
                "exit_breakdown": dict(Counter(t.exit_reason for t in res.trades)),
            }
            for res in results
        },
    }
    json_path = logs_path / "backtest_summary.json"
    json_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    # Save equity curves for dashboard charting
    equity_payload = {
        "generated_at": generated_at,
        "days": days,
        "curves": {res.symbol: _downsample_equity(res.equity_curve) for res in results},
    }
    (logs_path / "backtest_equity.json").write_text(
        json.dumps(equity_payload, indent=2), encoding="utf-8"
    )

    # Append compact entry to backtest_history.json (keep last 15 runs)
    history_path = logs_path / "backtest_history.json"
    history = []
    if history_path.exists():
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
        except Exception:
            history = []
    if not isinstance(history, list):
        history = []

    total_trades = sum(int(r.metrics.get("total_trades", 0)) for r in results)
    avg_return_pct = (
        round(sum(r.metrics.get("total_return_pct", 0.0) for r in results) / len(results), 2)
        if results
        else 0.0
    )
    total_pnl = round(sum(r.metrics.get("net_pnl", 0.0) for r in results), 2)
    history.insert(
        0,
        {
            "generated_at": generated_at,
            "days": days,
            "timeframe": summary_payload["timeframe"],
            "symbols": [r.symbol for r in results],
            "total_trades": total_trades,
            "avg_return_pct": avg_return_pct,
            "total_net_pnl": total_pnl,
            "per_symbol": {
                r.symbol: {
                    "trades": int(r.metrics.get("total_trades", 0)),
                    "win_rate_pct": r.metrics.get("win_rate_pct", 0.0),
                    "total_return_pct": r.metrics.get("total_return_pct", 0.0),
                    "max_drawdown_pct": r.metrics.get("max_drawdown_pct", 0.0),
                    "profit_factor": r.metrics.get("profit_factor", 0.0),
                }
                for r in results
            },
        },
    )
    history_path.write_text(json.dumps(history[:15], indent=2), encoding="utf-8")

    lines = [
        f"# Recap Backtest ({days} jours)",
        "",
        f"Généré le : `{summary_payload['generated_at']}`",
        "",
        "## Synthèse par paire",
        "",
        "| Paire | TF | Trades | Win Rate | Rendement | PnL Net (USDT) | Max DD | Profit Factor | Expectancy (R) | Frais (USDT) | Sharpe |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for res in results:
        m = res.metrics
        lines.append(
            f"| {res.symbol} | {res.timeframe} | {int(m['total_trades'])} | "
            f"{m['win_rate_pct']:.1f}% | {m['total_return_pct']:+.2f}% | "
            f"{m['net_pnl']:+.2f} | {m['max_drawdown_pct']:.2f}% | "
            f"{m['profit_factor']:.2f} | {m['expectancy_r']:+.2f}R | "
            f"{m['total_fees_usdt']:.2f} | {m['sharpe_ratio']:.2f} |"
        )

    lines.extend(["", "## Répartition des sorties", ""])
    for res in results:
        counts = Counter(t.exit_reason for t in res.trades)
        formatted = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "aucun trade"
        lines.append(f"- **{res.symbol}** : {formatted}")

    if all_trades:
        best = max(all_trades, key=lambda t: t.net_pnl)
        worst = min(all_trades, key=lambda t: t.net_pnl)
        lines.extend(
            [
                "",
                "## Trades extrêmes",
                "",
                f"- **Meilleur trade** : `{best.symbol}` {best.side} ({best.entry_time.strftime('%Y-%m-%d %H:%M')}) -> `{best.net_pnl:+.2f} USDT` ({best.r_multiple:+.2f}R, `{best.exit_reason}`)",
                f"- **Pire trade** : `{worst.symbol}` {worst.side} ({worst.entry_time.strftime('%Y-%m-%d %H:%M')}) -> `{worst.net_pnl:+.2f} USDT` ({worst.r_multiple:+.2f}R, `{worst.exit_reason}`)",
            ]
        )

    md_path = logs_path / "backtest_recap.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, json_path


def generate_paper_recap(
    trades_csv: str | Path = "logs/paper_trades.csv",
    state_json: str | Path = "logs/paper_state.json",
    output_md: str | Path = "logs/paper_recap.md",
) -> Path:
    """Summarize paper trading journal into a Markdown report ready for Antigravity analysis."""
    out = Path(output_md)
    out.parent.mkdir(parents=True, exist_ok=True)

    state = {}
    state_path = Path(state_json)
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))

    trades_path = Path(trades_csv)
    lines = [
        "# Recap Paper Trading",
        "",
        f"Généré le : `{datetime.now(timezone.utc).isoformat()}`",
        "",
    ]

    if state:
        lines.extend(
            [
                "## État du compte simulé",
                "",
                f"- **Cash disponible** : `{state.get('cash', 0.0):.2f} USDT`",
                f"- **Positions ouvertes** : `{len(state.get('positions', {}))}`",
                f"- **PnL réalisé du jour** : `{state.get('realized_pnl_today', 0.0):+.2f} USDT`",
                f"- **Trades ouverts aujourd'hui** : `{state.get('trades_opened_today', 0)}`",
                "",
            ]
        )

    if not trades_path.exists() or trades_path.stat().st_size == 0:
        lines.append("_Aucun trade clôturé en paper trading pour le moment._\n")
        out.write_text("\n".join(lines), encoding="utf-8")
        return out

    df = pd.read_csv(trades_path)
    if df.empty:
        lines.append("_Aucun trade clôturé en paper trading pour le moment._\n")
        out.write_text("\n".join(lines), encoding="utf-8")
        return out

    total = len(df)
    wins = df[df["net_pnl"] > 0]
    losses = df[df["net_pnl"] <= 0]
    win_rate = len(wins) / total * 100.0
    net_pnl = df["net_pnl"].sum()
    fees = df["fees"].sum()
    avg_r = df["r_multiple"].mean()

    lines.extend(
        [
            "## Performance cumulée",
            "",
            f"- **Trades clôturés** : `{total}` ({len(wins)} gagnants / {len(losses)} perdants — **{win_rate:.1f}%**)",
            f"- **PnL net total** : `{net_pnl:+.2f} USDT` (frais inclus : `{fees:.2f} USDT`)",
            f"- **Expectancy moyenne** : `{avg_r:+.2f}R`",
            "",
            "## 10 derniers trades",
            "",
            "| Entrée | Sortie | Paire | Sens | PnL Net | R | Raison sortie |",
            "| :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
        ]
    )

    for _, row in df.tail(10).iterrows():
        lines.append(
            f"| {str(row['entry_time'])[:16]} | {str(row['exit_time'])[:16]} | "
            f"{row['symbol']} | {row['side']} | {row['net_pnl']:+.2f} | "
            f"{row['r_multiple']:+.2f}R | {row['exit_reason']} |"
        )

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
