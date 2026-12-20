"""Adapter OANDA v20 REST API.

Catatan riset: API v20 TIDAK tersedia untuk divisi OANDA Global Markets (BVI), yang
melayani penduduk Indonesia. Gunakan terutama untuk akun PRACTICE (demo) bila dapat dibuat.
Dokumentasi: https://developer.oanda.com/rest-live-v20/introduction/
"""
from __future__ import annotations

import os

import pandas as pd
import requests

from ..config import pip_size
from .base import Broker

URLS = {"practice": "https://api-fxpractice.oanda.com", "live": "https://api-fxtrade.oanda.com"}
GRAN = {"D1": "D", "H1": "H1", "H4": "H4", "W1": "W"}


def to_instrument(pair: str) -> str:
    return f"{pair[:3]}_{pair[3:6]}"


def from_instrument(inst: str) -> str:
    return inst.replace("_", "")


class OandaBroker(Broker):
    name = "oanda"

    def __init__(self, cfg: dict):
        oc = cfg["oanda"]
        self.env = oc.get("environment", "practice")
        self.is_live = self.env == "live"
        self.base = URLS[self.env]
        self.account = oc["account_id"] or os.environ.get("OANDA_ACCOUNT_ID", "")
        token = os.environ.get(oc.get("token_env", "OANDA_API_TOKEN"), "")
        if not token or not self.account:
            raise RuntimeError("OANDA: set OANDA_API_TOKEN dan oanda.account_id (atau OANDA_ACCOUNT_ID) di .env/config.")
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                               "Accept-Datetime-Format": "RFC3339"})

    def _req(self, method: str, path: str, **kw) -> dict:
        r = self.s.request(method, self.base + path, timeout=30, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"OANDA {method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json()

    def _fmt(self, pair: str, price: float) -> str:
        return f"{price:.3f}" if pip_size(pair) == 0.01 else f"{price:.5f}"

    def get_account(self) -> dict:
        a = self._req("GET", f"/v3/accounts/{self.account}/summary")["account"]
        return {"balance": float(a["balance"]), "equity": float(a["NAV"]), "currency": a["currency"]}

    def get_price(self, pair: str) -> dict:
        p = self._req("GET", f"/v3/accounts/{self.account}/pricing",
                      params={"instruments": to_instrument(pair)})["prices"][0]
        bid, ask = float(p["bids"][0]["price"]), float(p["asks"][0]["price"])
        return {"bid": bid, "ask": ask, "mid": (bid + ask) / 2, "spread_pips": (ask - bid) / pip_size(pair)}

    def get_candles(self, pair: str, timeframe: str = "D1", count: int = 5000) -> pd.DataFrame:
        js = self._req("GET", f"/v3/instruments/{to_instrument(pair)}/candles",
                       params={"granularity": GRAN.get(timeframe, "D"), "count": min(count, 5000), "price": "M"})
        rows = [{"time": c["time"], "open": float(c["mid"]["o"]), "high": float(c["mid"]["h"]),
                 "low": float(c["mid"]["l"]), "close": float(c["mid"]["c"])}
                for c in js["candles"] if c.get("complete")]
        df = pd.DataFrame(rows)
        df.index = pd.to_datetime(df.pop("time"), utc=True)
        return df

    def get_swap_rates(self, pairs: list[str]) -> dict[str, dict]:
        """Financing rate OANDA (desimal tahunan; + = diterima) untuk long/short."""
        insts = ",".join(to_instrument(p) for p in pairs)
        js = self._req("GET", f"/v3/accounts/{self.account}/instruments", params={"instruments": insts})
        out = {}
        for ins in js.get("instruments", []):
            fin = ins.get("financing") or {}
            if "longRate" in fin:
                out[from_instrument(ins["name"])] = {"long": float(fin["longRate"]), "short": float(fin["shortRate"])}
        return out

    def get_positions(self) -> list[dict]:
        trades = self._req("GET", f"/v3/accounts/{self.account}/openTrades")["trades"]
        out = []
        for t in trades:
            units = float(t["currentUnits"])
            out.append({"id": t["id"], "pair": from_instrument(t["instrument"]),
                        "side": "long" if units > 0 else "short", "units": abs(units),
                        "entry": float(t["price"]),
                        "stop": float(t["stopLossOrder"]["price"]) if t.get("stopLossOrder") else None,
                        "tp": float(t["takeProfitOrder"]["price"]) if t.get("takeProfitOrder") else None,
                        "unrealized_pl": float(t.get("unrealizedPL", 0)), "open_time": t["openTime"]})
        return out

    def closed_position_info(self, position_id) -> dict | None:
        """P/L lengkap trade yang sudah tertutup (realizedPL + financing/swap)."""
        t = self._req("GET", f"/v3/accounts/{self.account}/trades/{position_id}").get("trade", {})
        if t.get("state") != "CLOSED":
            return None
        fin = float(t.get("financing", 0) or 0)
        return {"id": str(position_id), "exit_price": float(t.get("averageClosePrice", 0) or 0),
                "pnl": float(t.get("realizedPL", 0) or 0) + fin, "swap": fin,
                "reason": "ditutup di broker (stop/TP/manual)", "exit_time": t.get("closeTime")}

    def place_market_order(self, pair, side, units, stop, tp=None, comment=""):
        order = {"type": "MARKET", "instrument": to_instrument(pair),
                 "units": str(int(units) if side == "long" else -int(units)),
                 "timeInForce": "FOK", "positionFill": "DEFAULT",
                 "stopLossOnFill": {"price": self._fmt(pair, stop), "timeInForce": "GTC"},
                 "clientExtensions": {"comment": comment[:120], "tag": "forex-agent"}}
        if tp:
            order["takeProfitOnFill"] = {"price": self._fmt(pair, tp)}
        js = self._req("POST", f"/v3/accounts/{self.account}/orders", json={"order": order})
        fill = js.get("orderFillTransaction")
        if not fill:
            raise RuntimeError(f"Order tidak terisi: {js.get('orderCancelTransaction', js)}")
        tid = (fill.get("tradeOpened") or {}).get("tradeID", fill["id"])
        return {"id": tid, "fill_price": float(fill["price"])}

    def modify_stop(self, position_id, stop):
        pos = [p for p in self.get_positions() if p["id"] == str(position_id)]
        pair = pos[0]["pair"] if pos else "EURUSD"
        self._req("PUT", f"/v3/accounts/{self.account}/trades/{position_id}/orders",
                  json={"stopLoss": {"price": self._fmt(pair, stop), "timeInForce": "GTC"}})

    def close_position(self, position_id):
        js = self._req("PUT", f"/v3/accounts/{self.account}/trades/{position_id}/close")
        f = js.get("orderFillTransaction", {})
        return {"exit_price": float(f.get("price", 0)), "pnl": float(f.get("pl", 0))}
