"""Uji integrasi offline: paper broker + agen dengan data sintetis (tanpa jaringan)."""
from datetime import datetime, timezone

import pandas as pd
import pytest

from forex_agent import agent as agent_mod
from forex_agent.brokers import paper as paper_mod
from forex_agent.data import synthetic_ohlc


@pytest.fixture
def offline(monkeypatch, cfg):
    daily = synthetic_ohlc(1500, seed=3)
    # buat bar terakhir menjadi breakout kuat agar ada sinyal BUY
    hourly = daily.tail(48).copy()
    hourly.index = pd.date_range(end=pd.Timestamp.now(tz="UTC").floor("h"), periods=48, freq="h")

    def fake_yahoo(pair, years=15, timeframe="D1", retries=3):
        return hourly.copy() if timeframe == "H1" else daily.copy()

    monkeypatch.setattr(paper_mod, "fetch_yahoo", fake_yahoo)
    monkeypatch.setattr(agent_mod, "get_history", lambda pair, cfg, **kw: daily.copy())
    monkeypatch.setattr(agent_mod, "closed_bars", lambda df, tf="D1": df)
    monkeypatch.setattr(agent_mod, "fetch_calendar", lambda cfg: [])
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "pairs": {
        "EURUSD": {"status": "approved", "params": cfg["strategy"]["default_params"], "carry_long_pct": 0.0}}}
    monkeypatch.setattr(agent_mod, "run_research", lambda cfg, **kw: report)
    cfg["universe"] = ["EURUSD"]
    return cfg, daily, hourly


def test_paper_broker_stop_and_pnl(offline):
    cfg, daily, hourly = offline
    from forex_agent.journal import Journal
    from forex_agent.brokers.paper import PaperBroker
    j = Journal(cfg["paths"]["db_abs"])
    b = PaperBroker(cfg, j)
    px = b.get_price("EURUSD")
    res = b.place_market_order("EURUSD", "long", 10_000, stop=px["mid"] + 1.0)  # stop di atas harga -> kena
    j.execute("UPDATE paper_positions SET last_check=?", ((hourly.index[0] - pd.Timedelta(hours=2)).isoformat(),))
    closed = b.update()
    assert closed and closed[0]["id"] == res["id"]
    assert b.get_positions() == []
    assert j.get("paper_balance") == pytest.approx(cfg["paper_starting_balance"] + closed[0]["pnl"])


def test_agent_cycle_approval_then_execute(offline, monkeypatch):
    cfg, daily, hourly = offline
    cfg["mode"] = "approval"
    a = agent_mod.ForexAgent(cfg)
    monkeypatch.setattr(a, "_extra_filters", lambda *x: [])
    # paksa sinyal BUY
    from forex_agent.strategy import Signal
    price = float(hourly["close"].iloc[-1])
    sig = Signal("EURUSD", "BUY", price, stop=price - 0.01, atr=0.004, trend_score=1.0, params=cfg["strategy"]["default_params"])
    monkeypatch.setattr(agent_mod, "latest_signal", lambda *x, **k: sig)
    a.cycle()
    pend = a.j.signals(status="pending")
    assert len(pend) == 1 and pend[0]["units"] > 0
    out = a.execute(pend[0]["id"])
    assert out["ok"]
    assert len(a.broker.get_positions()) == 1
    assert a.j.trades(status="open")[0]["pair"] == "EURUSD"
    # siklus kedua tidak menggandakan posisi
    a.cycle()
    assert len(a.broker.get_positions()) == 1


def test_agent_paused_does_nothing(offline):
    cfg, *_ = offline
    a = agent_mod.ForexAgent(cfg)
    a.j.set("paused", True)
    assert a.cycle()["actions"] == []


def test_telegram_approve_flow_executes_once(offline, monkeypatch):
    cfg, daily, hourly = offline
    a = agent_mod.ForexAgent(cfg)
    monkeypatch.setattr(a, "_extra_filters", lambda *x: [])
    from forex_agent.strategy import Signal
    price = float(hourly["close"].iloc[-1])
    sig = Signal("EURUSD", "BUY", price, stop=price - 0.01, atr=0.004, trend_score=1.0,
                 params=cfg["strategy"]["default_params"])
    monkeypatch.setattr(agent_mod, "latest_signal", lambda *x, **k: sig)
    a.cycle()
    sid = a.j.signals(status="pending")[0]["id"]
    assert "dieksekusi" in a.handle_telegram("callback", f"ok:{sid}")
    assert "tidak dieksekusi" in a.handle_telegram("callback", f"ok:{sid}")  # klik ganda tidak membuka posisi kedua
    assert len(a.broker.get_positions()) == 1
    assert "dijeda" in a.handle_telegram("command", "/jeda") and a.j.get("paused") is True
