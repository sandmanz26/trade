"""Antarmuka broker. Semua broker mengembalikan struktur data yang sama."""
from __future__ import annotations

from abc import ABC, abstractmethod


class Broker(ABC):
    name = "base"
    is_live = False

    @abstractmethod
    def get_account(self) -> dict:
        """{'balance', 'equity', 'currency'}"""

    @abstractmethod
    def get_price(self, pair: str) -> dict:
        """{'bid', 'ask', 'mid', 'spread_pips'}"""

    @abstractmethod
    def get_positions(self) -> list[dict]:
        """[{'id','pair','side','units','entry','stop','tp','unrealized_pl','open_time'}]"""

    @abstractmethod
    def place_market_order(self, pair: str, side: str, units: float, stop: float,
                           tp: float | None = None, comment: str = "") -> dict:
        """side: 'long'|'short'. Return {'id', 'fill_price'}"""

    @abstractmethod
    def modify_stop(self, position_id: str, stop: float) -> None: ...

    @abstractmethod
    def close_position(self, position_id: str) -> dict:
        """Return {'exit_price', 'pnl'}"""

    def update(self) -> list[dict]:
        """Untuk broker simulasi: proses stop/TP. Return daftar posisi yang tertutup."""
        return []

    def get_candles(self, pair: str, timeframe: str = "D1", count: int = 5000):
        raise NotImplementedError

    def mid_price(self, pair: str) -> float | None:
        try:
            return float(self.get_price(pair)["mid"])
        except Exception:  # noqa: BLE001
            return None
