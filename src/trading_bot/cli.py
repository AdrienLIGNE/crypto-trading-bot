from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv

from trading_bot.backtester import run_backtest
from trading_bot.data_loader import load_or_download_klines
from trading_bot.models import BacktestResult, BotConfig, DailySetups
from trading_bot.notifier import TelegramNotifier
from trading_bot.paper_trader import PaperTradingEngine
from trading_bot.recap import generate_backtest_recap, generate_paper_recap


def _setup_logging(log_file: Optional[Path] = None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def _load_configs(config_path: str, setups_path: str, use_setups: bool) -> tuple[BotConfig, Optional[DailySetups]]:
    bot_cfg = BotConfig.from_file(config_path)
    daily_setups = None
    if use_setups and Path(setups_path).exists():
        daily_setups = DailySetups.from_file(setups_path)
    return bot_cfg, daily_setups


def cmd_download(args: argparse.Namespace) -> int:
    bot_cfg = BotConfig.from_file(args.config)
    symbols = args.symbols or bot_cfg.symbols
    timeframe = args.timeframe or bot_cfg.timeframe

    for sym in symbols:
        df = load_or_download_klines(
            symbol=sym,
            timeframe=timeframe,
            days=args.days,
            data_dir=args.data_dir,
            force_refresh=args.refresh,
        )
        print(f"[OK] {sym} ({timeframe}, {args.days}j) : {len(df)} bougies -> {args.data_dir}/")
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    bot_cfg, daily_setups = _load_configs(args.config, args.setups, not args.ignore_setups)
    if args.timeframe:
        bot_cfg.timeframe = args.timeframe
    if args.allow_short:
        bot_cfg.allow_short = True

    symbols = args.symbols or bot_cfg.symbols
    results: List[BacktestResult] = []
    htf_tf = bot_cfg.strategy.htf_timeframe

    print(
        f"\n=== Backtest ({bot_cfg.strategy.mode}) | TF={bot_cfg.timeframe} | HTF={htf_tf or 'off'} | {args.days}j "
        f"| Capital={bot_cfg.initial_capital:.0f} USDT | Frais={bot_cfg.fee_rate_bps} bps | Slippage={bot_cfg.slippage_bps} bps ===\n"
    )
    for sym in symbols:
        df = load_or_download_klines(
            symbol=sym,
            timeframe=bot_cfg.timeframe,
            days=args.days,
            data_dir=args.data_dir,
            force_refresh=args.refresh,
        )
        htf_df = None
        if htf_tf and htf_tf != bot_cfg.timeframe:
            htf_df = load_or_download_klines(
                symbol=sym,
                timeframe=htf_tf,
                days=args.days,
                data_dir=args.data_dir,
                force_refresh=args.refresh,
            )
        res = run_backtest(df=df, symbol=sym, bot_cfg=bot_cfg, daily_setups=daily_setups, htf_df=htf_df)
        results.append(res)
        m = res.metrics
        print(
            f"{sym:8s} | Trades: {int(m['total_trades']):3d} | WinRate: {m['win_rate_pct']:5.1f}% "
            f"| Ret: {m['total_return_pct']:+6.2f}% ({m['net_pnl']:+8.2f} USDT) "
            f"| MaxDD: {m['max_drawdown_pct']:5.2f}% | PF: {m['profit_factor']:5.2f} "
            f"| Exp: {m['expectancy_r']:+.2f}R | Frais: {m['total_fees_usdt']:6.2f}"
        )

    md_path, json_path = generate_backtest_recap(results, days=args.days, logs_dir=args.logs_dir)
    print(f"\nRapport généré : {md_path}")
    print(f"Résumé JSON    : {json_path}")
    print(f"Journal trades : {Path(args.logs_dir) / 'backtest_trades.csv'}")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    _setup_logging(Path(args.logs_dir) / "paper_bot.log")
    bot_cfg = BotConfig.from_file(args.config)
    if args.timeframe:
        bot_cfg.timeframe = args.timeframe
    engine = PaperTradingEngine(
        bot_cfg=bot_cfg,
        setups_path=args.setups,
        logs_dir=args.logs_dir,
    )
    if args.once:
        status = engine.step_once()
        print(json.dumps(status, indent=2))
        return 0

    engine.run_forever(poll_seconds=args.poll)
    return 0


def cmd_recap(args: argparse.Namespace) -> int:
    out = generate_paper_recap(
        trades_csv=Path(args.logs_dir) / "paper_trades.csv",
        state_json=Path(args.logs_dir) / "paper_state.json",
        output_md=Path(args.logs_dir) / "paper_recap.md",
    )
    print(out.read_text(encoding="utf-8"))
    print(f"Rapport sauvegardé : {out}")
    return 0


def cmd_notify_test(args: argparse.Namespace) -> int:
    bot_cfg = BotConfig.from_file(args.config)
    notifier = TelegramNotifier.from_env()
    if not notifier.enabled:
        print("[ERREUR] Telegram non configuré : définis TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID dans .env ou les variables d'environnement.")
        return 1
    ok, detail = notifier.send_test(mode=bot_cfg.mode)
    if ok:
        print("[OK] Message de test envoyé sur Telegram !")
        return 0
    print(f"[ERREUR] Échec envoi Telegram : {detail}")
    return 1


def cmd_dashboard(args: argparse.Namespace) -> int:
    import os

    import uvicorn

    from trading_bot.dashboard.app import create_app

    _setup_logging(Path(args.logs_dir) / "dashboard.log")
    autostart = args.autostart_bot or os.getenv("BOT_AUTOSTART", "").lower() in ("1", "true", "yes")
    poll = args.poll if args.poll is not None else int(os.getenv("BOT_POLL_SECONDS", "30"))
    app = create_app(
        config_path=args.config,
        setups_path=args.setups,
        data_dir=args.data_dir,
        logs_dir=args.logs_dir,
        autostart_bot=autostart,
        poll_seconds=poll,
    )
    print(
        f"\nDashboard lancé sur http://{args.host}:{args.port} "
        f"(autostart_bot={autostart}, poll={poll}s — Ctrl+C pour arrêter)\n"
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trading-bot",
        description="Bot de day trading crypto déterministe + passerelle setups Antigravity",
    )
    parser.add_argument("--config", default="config/bot_config.json", help="Chemin vers bot_config.json")
    parser.add_argument("--setups", default="config/daily_setups.json", help="Chemin vers daily_setups.json")
    parser.add_argument("--data-dir", default="data", help="Dossier de cache OHLCV")
    parser.add_argument("--logs-dir", default="logs", help="Dossier des logs et rapports")

    sub = parser.add_subparsers(dest="command", required=True)

    p_dl = sub.add_parser("download", help="Télécharger les bougies historiques Binance")
    p_dl.add_argument("--symbols", nargs="+", help="Ex: BTCUSDT ETHUSDT")
    p_dl.add_argument("--timeframe", help="Ex: 5m, 15m, 1h")
    p_dl.add_argument("--days", type=int, default=30, help="Nombre de jours d'historique")
    p_dl.add_argument("--refresh", action="store_true", help="Forcer le re-téléchargement")
    p_dl.set_defaults(func=cmd_download)

    p_bt = sub.add_parser("backtest", help="Lancer un backtest réaliste sur données historiques")
    p_bt.add_argument("--symbols", nargs="+", help="Ex: BTCUSDT ETHUSDT SOLUSDT")
    p_bt.add_argument("--timeframe", help="Ex: 5m, 15m, 1h")
    p_bt.add_argument("--days", type=int, default=30, help="Nombre de jours à backtester")
    p_bt.add_argument("--refresh", action="store_true", help="Forcer le re-téléchargement des bougies")
    p_bt.add_argument("--ignore-setups", action="store_true", help="Ignorer daily_setups.json pendant le backtest")
    p_bt.add_argument("--allow-short", action="store_true", help="Activer aussi les positions SHORT (mode futures)")
    p_bt.set_defaults(func=cmd_backtest)

    p_paper = sub.add_parser("paper", help="Démarrer le moteur de paper trading temps réel")
    p_paper.add_argument("--timeframe", help="Ex: 5m, 15m, 1h")
    p_paper.add_argument("--poll", type=int, default=30, help="Intervalle de vérification en secondes")
    p_paper.add_argument("--once", action="store_true", help="Exécuter un seul cycle puis quitter")
    p_paper.set_defaults(func=cmd_paper)

    p_recap = sub.add_parser("recap", help="Générer le rapport Markdown du paper trading")
    p_recap.set_defaults(func=cmd_recap)

    p_tg = sub.add_parser("notify-test", help="Envoyer un message de test sur Telegram")
    p_tg.set_defaults(func=cmd_notify_test)

    p_dash = sub.add_parser("dashboard", help="Lancer le dashboard web local (GUI)")
    p_dash.add_argument("--host", default="127.0.0.1", help="Adresse d'écoute (défaut: 127.0.0.1)")
    p_dash.add_argument("--port", type=int, default=8080, help="Port HTTP (défaut: 8080)")
    p_dash.add_argument(
        "--autostart-bot",
        action="store_true",
        help="Démarrer automatiquement la boucle paper trading au lancement du serveur",
    )
    p_dash.add_argument(
        "--poll",
        type=int,
        default=None,
        help="Intervalle de vérification en secondes pour le bot auto-démarré (défaut: 30)",
    )
    p_dash.set_defaults(func=cmd_dashboard)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
