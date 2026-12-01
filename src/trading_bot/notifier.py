from __future__ import annotations

import html
import logging
import os
from typing import Iterable, Optional

import requests

from trading_bot.models import Position, Trade

logger = logging.getLogger("trading_bot.notifier")

TELEGRAM_API_BASE = "https://api.telegram.org"


def _fmt_price(val: float) -> str:
    if val >= 1000:
        return f"{val:,.2f}"
    if val >= 10:
        return f"{val:,.4f}"
    return f"{val:,.6f}"


class TelegramNotifier:
    """Lightweight Telegram Bot API notifier.

    Silently disabled when `TELEGRAM_BOT_TOKEN` or `TELEGRAM_CHAT_ID` is not set.
    Never raises on network errors so trading execution is never interrupted.
    """

    def __init__(
        self,
        bot_token: Optional[str] = None,
        chat_id: Optional[str] = None,
        timeout: int = 8,
    ) -> None:
        self.bot_token = (bot_token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self.timeout = timeout

    @classmethod
    def from_env(cls) -> "TelegramNotifier":
        return cls(
            bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        )

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def send(self, text: str) -> tuple[bool, str]:
        if not self.enabled:
            return False, "telegram_not_configured"
        url = f"{TELEGRAM_API_BASE}/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            resp = requests.post(url, json=payload, timeout=self.timeout)
            if not resp.ok:
                detail = resp.text[:200]
                logger.warning("Échec envoi Telegram (%s): %s", resp.status_code, detail)
                return False, f"http_{resp.status_code}: {detail}"
            return True, "ok"
        except requests.RequestException as exc:
            logger.warning("Erreur réseau Telegram: %s", exc)
            return False, str(exc)

    def send_test(self, mode: str = "paper") -> tuple[bool, str]:
        tag = mode.upper()
        msg = (
            f"🤖 <b>CryptoBot [{tag}] — Test Telegram OK</b>\n"
            f"Les notifications sont bien connectées."
        )
        return self.send(msg)

    def notify_startup(
        self,
        mode: str,
        symbols: Iterable[str],
        timeframe: str,
        equity: float,
    ) -> tuple[bool, str]:
        sym_list = ", ".join(symbols)
        msg = (
            f"🚀 <b>CryptoBot [{mode.upper()}] démarré</b>\n"
            f"• Timeframe : <code>{html.escape(timeframe)}</code>\n"
            f"• Capital : <b>{equity:,.2f} USDT</b>\n"
            f"• Paires : <code>{html.escape(sym_list)}</code>"
        )
        return self.send(msg)

    def notify_open(self, position: Position, equity: float, mode: str = "paper") -> tuple[bool, str]:
        icon = "🟢" if position.side == "LONG" else "🔴"
        tp_text = _fmt_price(position.take_profit) if position.take_profit is not None else "Trailing ATR"
        msg = (
            f"{icon} <b>OUVERTURE {position.side} — {html.escape(position.symbol)}</b> [{mode.upper()}]\n"
            f"• Entrée : <code>{_fmt_price(position.entry_price)}</code>\n"
            f"• Quantité : <code>{position.quantity:.6f}</code> ({position.notional:,.2f} USDT)\n"
            f"• Stop-Loss : <code>{_fmt_price(position.stop_loss)}</code>\n"
            f"• Take-Profit : <code>{tp_text}</code>\n"
            f"• Equity : <b>{equity:,.2f} USDT</b>\n"
            f"• Signal : <i>{html.escape(position.entry_reason)}</i>"
        )
        return self.send(msg)

    def notify_close(
        self,
        trade: Trade,
        equity: float,
        daily_pnl: float,
        mode: str = "paper",
    ) -> tuple[bool, str]:
        icon = "✅" if trade.net_pnl > 0 else "❌"
        msg = (
            f"{icon} <b>CLÔTURE {trade.side} — {html.escape(trade.symbol)}</b> [{mode.upper()}]\n"
            f"• Raison : <code>{html.escape(trade.exit_reason)}</code>\n"
            f"• Prix : <code>{_fmt_price(trade.entry_price)}</code> → <code>{_fmt_price(trade.exit_price)}</code>\n"
            f"• PnL Net : <b>{trade.net_pnl:+,.2f} USDT</b> (<b>{trade.r_multiple:+.2f}R</b>)\n"
            f"• Frais : <code>{trade.fees:.2f} USDT</code>\n"
            f"• PnL du jour : <code>{daily_pnl:+,.2f} USDT</code> | Equity : <b>{equity:,.2f} USDT</b>"
        )
        return self.send(msg)

    def notify_circuit_breaker(
        self,
        daily_pnl: float,
        equity: float,
        max_daily_loss_pct: float,
        mode: str = "paper",
    ) -> tuple[bool, str]:
        msg = (
            f"🛑 <b>COUPE-CIRCUIT JOURNALIER [{mode.upper()}]</b>\n"
            f"La limite de perte journalière (-{max_daily_loss_pct:.1f}%) est atteinte.\n"
            f"• PnL du jour : <b>{daily_pnl:+,.2f} USDT</b>\n"
            f"• Equity : <b>{equity:,.2f} USDT</b>\n"
            f"Aucune nouvelle position ne sera ouverte avant 00:00 UTC."
        )
        return self.send(msg)
