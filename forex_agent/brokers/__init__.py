from __future__ import annotations

from ..journal import Journal
from .base import Broker


def make_broker(cfg: dict, journal: Journal) -> Broker:
    name = cfg.get("broker", "paper").lower()
    if name == "paper":
        from .paper import PaperBroker
        return PaperBroker(cfg, journal)
    if name == "oanda":
        from .oanda import OandaBroker
        return OandaBroker(cfg)
    if name == "mt5":
        from .mt5 import MT5Broker
        return MT5Broker(cfg)
    raise ValueError(f"Broker tidak dikenal: {name}")
