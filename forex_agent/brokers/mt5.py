"""Adapter MetaTrader 5 (paket resmi `MetaTrader5`).

* Hanya berjalan di Windows, dengan terminal MT5 terpasang & login ke akun broker Anda.
* Ini jalur paling praktis untuk broker berlisensi di Indonesia (mis. yang menyediakan MT5).
Dokumentasi: https://www.mql5.com/en/docs/python_metatrader5
"""
from __future__ import annotations

import math
import os

import pandas as pd

from .base import Broker

TF = {"D1": "TIMEFRAME_D1", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "W1": "TIMEFRAME_W1"}


class MT5Broker(Broker):
    name = "mt5"

    def __init__(self, cfg: dict):
        try:
            import MetaTrader5 as mt5  # type: ignore
        except ImportError as exc:  # pragma: no cover - butuh Windows
            raise RuntimeError("Paket MetaTrader5 tidak terpasang. Jalankan di Windows: pip install MetaTrader5") from exc
        self.mt5 = mt5
        mc = cfg["mt5"]
        self.magic = int(mc.get("magic", 260419))
        self.suffix = mc.get("symbol_suffix", "")
        kwargs = {}
        if mc.get("path"):
            kwargs["path"] = mc["path"]
        if mc.get("login"):
            kwargs.update(login=int(mc["login"]), server=mc["server"],
                          password=os.environ.get(mc.get("password_env", "MT5_PASSWORD"), ""))
        if not mt5.initialize(**kwargs):
            raise RuntimeError(f"MT5 initialize gagal: {mt5.last_error()}")
        info = mt5.account_info()
        # trade_mode: 0 = demo, 1 = contest, 2 = real
        self.is_live = bool(info and info.trade_mode == 2)

    def sym(self, pair: str) -> str:
        s = pair + self.suffix
        self.mt5.symbol_select(s, True)
        return s

    def get_account(self) -> dict:
        a = self.mt5.account_info()
        return {"balance": a.balance, "equity": a.equity, "currency": a.currency}

    def get_price(self, pair: str) -> dict:
        s = self.sym(pair)
        t = self.mt5.symbol_info_tick(s)
        info = self.mt5.symbol_info(s)
        pip = info.point * (10 if info.digits in (3, 5) else 1)
        return {"bid": t.bid, "ask": t.ask, "mid": (t.bid + t.ask) / 2, "spread_pips": (t.ask - t.bid) / pip}

    def get_candles(self, pair: str, timeframe: str = "D1", count: int = 5000) -> pd.DataFrame:
        tf = getattr(self.mt5, TF.get(timeframe, "TIMEFRAME_D1"))
        rates = self.mt5.copy_rates_from_pos(self.sym(pair), tf, 1, count)  # mulai 1 = bar yang sudah tutup
        df = pd.DataFrame(rates)
        df.index = pd.to_datetime(df.pop("time"), unit="s", utc=True)
        return df[["open", "high", "low", "close"]]

    def get_swap_rates(self, pairs: list[str]) -> dict[str, dict]:
        """Swap broker dikonversi ke desimal tahunan (+ = diterima) atas notional.

        swap_mode MT5: 1 = poin/lot/hari, 4 = mata uang deposit/lot/hari,
        5/6 = bunga tahunan (%). Mode lain -> tidak dikonversi (dipakai model).
        """
        m, out = self.mt5, {}
        acct_ccy = m.account_info().currency
        for pair in pairs:
            try:
                s = self.sym(pair)
                info = m.symbol_info(s)
                tick = m.symbol_info_tick(s)
                if info is None or tick is None:
                    continue
                price = (tick.bid + tick.ask) / 2
                mode = info.swap_mode
                if mode == 1:      # poin per lot per hari
                    conv = lambda v: v * info.point * 365 / price  # noqa: E731
                elif mode == 4 and acct_ccy == "USD":  # USD per lot per hari
                    notional_usd = info.trade_contract_size * (price if pair.endswith("USD") else 1.0)
                    conv = lambda v, n=notional_usd: v * 365 / n  # noqa: E731
                elif mode in (5, 6):  # bunga tahunan %
                    conv = lambda v: v / 100  # noqa: E731
                else:
                    continue
                out[pair] = {"long": conv(info.swap_long), "short": conv(info.swap_short)}
            except Exception:  # noqa: BLE001
                continue
        return out

    def get_positions(self) -> list[dict]:
        out = []
        for p in self.mt5.positions_get() or []:
            if p.magic != self.magic:
                continue  # hanya posisi milik agen ini
            info = self.mt5.symbol_info(p.symbol)
            out.append({"id": str(p.ticket), "pair": p.symbol[:6], "side": "long" if p.type == 0 else "short",
                        "units": p.volume * info.trade_contract_size, "lots": p.volume, "entry": p.price_open,
                        "stop": p.sl or None, "tp": p.tp or None, "unrealized_pl": p.profit,
                        "open_time": pd.Timestamp(p.time, unit="s", tz="UTC").isoformat()})
        return out

    def _filling(self, info) -> int:
        m = self.mt5
        fm = info.filling_mode
        if fm & 1:
            return m.ORDER_FILLING_FOK
        if fm & 2:
            return m.ORDER_FILLING_IOC
        return m.ORDER_FILLING_RETURN

    def _lots(self, info, units: float) -> float:
        lots = units / info.trade_contract_size
        step = info.volume_step
        lots = math.floor(lots / step) * step
        return round(min(max(lots, 0.0), info.volume_max), 2)

    def place_market_order(self, pair, side, units, stop, tp=None, comment=""):
        m = self.mt5
        s = self.sym(pair)
        info = m.symbol_info(s)
        lots = self._lots(info, units)
        if lots < info.volume_min:
            raise RuntimeError(f"Ukuran {lots} lot < minimum broker {info.volume_min}. Naikkan modal/risiko.")
        tick = m.symbol_info_tick(s)
        req = {"action": m.TRADE_ACTION_DEAL, "symbol": s, "volume": lots,
               "type": m.ORDER_TYPE_BUY if side == "long" else m.ORDER_TYPE_SELL,
               "price": tick.ask if side == "long" else tick.bid,
               "sl": round(stop, info.digits), "deviation": 20, "magic": self.magic,
               "comment": comment[:31], "type_time": m.ORDER_TIME_GTC, "type_filling": self._filling(info)}
        if tp:
            req["tp"] = round(tp, info.digits)
        res = m.order_send(req)
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            raise RuntimeError(f"order_send gagal: {getattr(res, 'retcode', None)} {getattr(res, 'comment', m.last_error())}")
        return {"id": str(res.order), "fill_price": res.price}

    def modify_stop(self, position_id, stop):
        m = self.mt5
        pos = m.positions_get(ticket=int(position_id))
        if not pos:
            return
        p = pos[0]
        info = m.symbol_info(p.symbol)
        res = m.order_send({"action": m.TRADE_ACTION_SLTP, "position": p.ticket, "symbol": p.symbol,
                            "sl": round(stop, info.digits), "tp": p.tp, "magic": self.magic})
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            raise RuntimeError(f"Ubah SL gagal: {getattr(res, 'comment', m.last_error())}")

    def close_position(self, position_id):
        m = self.mt5
        p = m.positions_get(ticket=int(position_id))[0]
        info = m.symbol_info(p.symbol)
        tick = m.symbol_info_tick(p.symbol)
        req = {"action": m.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume, "position": p.ticket,
               "type": m.ORDER_TYPE_SELL if p.type == 0 else m.ORDER_TYPE_BUY,
               "price": tick.bid if p.type == 0 else tick.ask, "deviation": 20, "magic": self.magic,
               "comment": "forex-agent close", "type_time": m.ORDER_TIME_GTC, "type_filling": self._filling(info)}
        res = m.order_send(req)
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            raise RuntimeError(f"Tutup posisi gagal: {getattr(res, 'comment', m.last_error())}")
        return {"exit_price": res.price, "pnl": p.profit}
