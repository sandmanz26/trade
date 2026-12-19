"""Broker SIMULASI (paper trading) — default dan paling aman.

Memakai harga nyata dari Yahoo Finance (bar 1 jam), menambahkan spread & slippage,
dan memeriksa stop/TP terhadap high/low bar 1 jam sejak pengecekan terakhir.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

import pandas as pd

from ..config import pip_size, spread_pips
from ..data import fetch_yahoo
from ..journal import Journal, now_iso
from ..risk import quote_to_account_rate
from .base import Broker


class PaperBroker(Broker):
    name = "paper"
    is_live = False

    def __init__(self, cfg: dict, journal: Journal):
        self.cfg = cfg
        self.j = journal
        if self.j.get("paper_balance") is None:
            self.j.set("paper_balance", float(cfg["paper_starting_balance"]))
        self._px: dict[str, tuple[float, pd.DataFrame]] = {}

    # ---- harga ----
    def _bars(self, pair: str) -> pd.DataFrame:
        cached = self._px.get(pair)
        if cached and time.time() - cached[0] < 300:
            return cached[1]
        df = fetch_yahoo(pair, timeframe="H1")
        self._px[pair] = (time.time(), df)
        return df

    def get_price(self, pair: str) -> dict:
        mid = float(self._bars(pair)["close"].iloc[-1])
        sp = spread_pips(self.cfg, pair)
        half = sp * pip_size(pair) / 2
        return {"bid": mid - half, "ask": mid + half, "mid": mid, "spread_pips": sp}

    def get_candles(self, pair: str, timeframe: str = "D1", count: int = 5000):
        return fetch_yahoo(pair, self.cfg["research"]["history_years"], timeframe)

    def _conv(self, pair: str, price: float) -> float:
        return quote_to_account_rate(pair, self.cfg["account_currency"], self.mid_price, price)

    # ---- akun & posisi ----
    def _rows(self) -> list[dict]:
        return self.j.query("SELECT * FROM paper_positions ORDER BY id")

    def get_positions(self) -> list[dict]:
        out = []
        for r in self._rows():
            try:
                mid = self.get_price(r["pair"])["mid"]
                d = 1 if r["side"] == "long" else -1
                upl = d * (mid - r["entry"]) * r["units"] * self._conv(r["pair"], mid)
            except Exception:  # noqa: BLE001
                upl = 0.0
            out.append({"id": str(r["id"]), "pair": r["pair"], "side": r["side"], "units": r["units"],
                        "entry": r["entry"], "stop": r["stop"], "tp": r["tp"], "unrealized_pl": upl,
                        "open_time": r["open_time"]})
        return out

    def get_account(self) -> dict:
        bal = float(self.j.get("paper_balance"))
        upl = sum(p["unrealized_pl"] for p in self.get_positions())
        return {"balance": bal, "equity": bal + upl, "currency": self.cfg["account_currency"]}

    # ---- order ----
    def place_market_order(self, pair, side, units, stop, tp=None, comment=""):
        px = self.get_price(pair)
        slip = self.cfg["costs"]["slippage_pips"] * pip_size(pair)
        fill = px["ask"] + slip if side == "long" else px["bid"] - slip
        pid = self.j.execute(
            "INSERT INTO paper_positions(pair,side,units,entry,stop,tp,open_time,last_check,comment)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (pair, side, float(units), fill, float(stop), tp, now_iso(), now_iso(), comment))
        return {"id": str(pid), "fill_price": fill}

    def modify_stop(self, position_id, stop):
        self.j.execute("UPDATE paper_positions SET stop=? WHERE id=?", (float(stop), int(position_id)))

    def _close(self, row: dict, exit_mid: float, reason: str) -> dict:
        sp_half = spread_pips(self.cfg, row["pair"]) * pip_size(row["pair"]) / 2
        slip = self.cfg["costs"]["slippage_pips"] * pip_size(row["pair"])
        d = 1 if row["side"] == "long" else -1
        exit_px = exit_mid - d * (sp_half + slip)
        pnl = d * (exit_px - row["entry"]) * row["units"] * self._conv(row["pair"], exit_px)
        self.j.set("paper_balance", float(self.j.get("paper_balance")) + pnl)
        self.j.execute("DELETE FROM paper_positions WHERE id=?", (row["id"],))
        return {"id": str(row["id"]), "pair": row["pair"], "exit_price": exit_px, "pnl": pnl, "reason": reason}

    def close_position(self, position_id):
        rows = [r for r in self._rows() if str(r["id"]) == str(position_id)]
        if not rows:
            raise KeyError(position_id)
        return self._close(rows[0], self.get_price(rows[0]["pair"])["mid"], "manual/sinyal")

    def update(self) -> list[dict]:
        """Periksa apakah stop/TP tersentuh oleh bar 1 jam sejak pengecekan terakhir."""
        closed = []
        for r in self._rows():
            try:
                bars = self._bars(r["pair"])
            except Exception:  # noqa: BLE001
                continue
            since = pd.Timestamp(r["last_check"])
            sub = bars[bars.index > since - pd.Timedelta(hours=1)]
            hit = None
            for t, b in sub.iterrows():
                if r["side"] == "long":
                    if b["open"] <= r["stop"]:
                        hit = (b["open"], "gap stop")
                    elif b["low"] <= r["stop"]:
                        hit = (r["stop"], "stop-loss")
                    elif r["tp"] and b["high"] >= r["tp"]:
                        hit = (r["tp"], "take-profit")
                else:
                    if b["open"] >= r["stop"]:
                        hit = (b["open"], "gap stop")
                    elif b["high"] >= r["stop"]:
                        hit = (r["stop"], "stop-loss")
                    elif r["tp"] and b["low"] <= r["tp"]:
                        hit = (r["tp"], "take-profit")
                if hit:
                    break
            if hit:
                closed.append(self._close(r, float(hit[0]), hit[1]))
            else:
                self.j.execute("UPDATE paper_positions SET last_check=? WHERE id=?",
                               (datetime.now(timezone.utc).isoformat(timespec="seconds"), r["id"]))
        return closed
