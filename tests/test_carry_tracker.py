import pandas as pd
import pytest

from forex_agent import carry_tracker as ct
from forex_agent.data import synthetic_ohlc
from forex_agent.journal import Journal

RATES = {"USD": {"rate": 4.0}, "EUR": {"rate": 2.5}, "GBP": {"rate": 4.0}, "AUD": {"rate": 4.9},
         "NZD": {"rate": 3.0}, "JPY": {"rate": 1.25}, "CAD": {"rate": 2.75}, "NOK": {"rate": 4.4},
         "SEK": {"rate": 1.9}}


def test_rank_weights_dollar_neutral():
    w = ct.rank_weights({"A": 3, "B": 1, "C": 2, "D": 0})
    assert sum(w.values()) == pytest.approx(0)
    assert sum(abs(v) for v in w.values()) == pytest.approx(2)
    assert w["A"] > 0 > w["D"]


def test_swap_direction_mapping():
    table = {"USDJPY": {"long": 0.02, "short": -0.03}, "EURUSD": {"long": -0.025, "short": 0.005}}
    assert ct._swap_for_exposure("JPY", +1, table) == -0.03   # long JPY = short USDJPY
    assert ct._swap_for_exposure("JPY", -1, table) == 0.02    # short JPY = long USDJPY
    assert ct._swap_for_exposure("EUR", +1, table) == -0.025  # long EUR = long EURUSD


def test_swap_table_priority(cfg):
    class FakeBroker:
        name = "mt5"

        def get_swap_rates(self, pairs):
            return {"EURUSD": {"long": -0.03, "short": 0.001}}
    cfg["carry_tracker"] = {"swap_overrides": {"AUDUSD": {"long": 0.5, "short": -2.0}}}
    t = ct.swap_table(cfg, RATES, FakeBroker())
    assert t["AUDUSD"]["long"] == pytest.approx(0.005) and t["AUDUSD"]["source"] == "config (manual)"
    assert t["EURUSD"]["long"] == -0.03 and "broker" in t["EURUSD"]["source"]
    assert t["USDJPY"]["long"] == pytest.approx((4.0 - 1.25) / 100 - 0.01)  # model


def test_tracker_forward_only_and_monthly_rebalance(cfg, monkeypatch):
    full = {p: synthetic_ohlc(800, seed=i + 1, start_price=1.0 + i * 0.1) for i, p in enumerate(ct.CCY_PAIR.values())}
    cut = {"n": 700}
    monkeypatch.setattr(ct, "get_history", lambda pair, cfg, **kw: full[pair].iloc[:cut["n"]])
    monkeypatch.setattr(ct, "fetch_policy_rates", lambda cfg: RATES)
    tr = ct.CarryTracker(cfg, Journal(cfg["paths"]["db_abs"]))
    st = tr.update()
    start = st["start"]
    assert len(tr.history()) == 1, "tidak boleh ada backfill sebelum tanggal mulai"
    assert st["exposures"]["AUD"] > 0 > st["exposures"]["JPY"]  # carry tertinggi long, terendah short
    cut["n"] = 760  # ~3 bulan dagang berikutnya
    st = tr.update()
    hist = tr.history()
    assert hist[0]["date"] == start and len(hist) == 61
    assert sum(1 for h in hist if h["event"] == "rebalance bulanan") >= 2
    assert st["nav"] != 1.0
    ev = tr.evaluation()
    assert ev["verdict"].startswith("Terlalu dini")
    # update ulang tanpa data baru tidak mengubah apa pun
    nav = st["nav"]
    assert tr.update()["nav"] == nav and len(tr.history()) == 61
