import numpy as np
import pandas as pd
import pytest

from forex_agent import indicators as ind
from forex_agent.backtest import run_backtest, walk_forward
from forex_agent.data import clean_ohlc, synthetic_ohlc
from forex_agent.risk import RiskManager, convert_rate, currency_exposure, position_units, quote_to_account_rate
from forex_agent.strategy import Signal, compute_features, latest_signal


def test_donchian_excludes_current_bar():
    df = synthetic_ohlc(300)
    up, lo = ind.donchian(df, 20)
    i = 100
    assert up.iloc[i] == df["high"].iloc[i - 20:i].max()
    assert lo.iloc[i] == df["low"].iloc[i - 20:i].min()


def test_atr_and_rsi_ranges():
    df = synthetic_ohlc(500)
    assert (ind.atr(df).dropna() > 0).all()
    r = ind.rsi(df["close"]).dropna()
    assert r.between(0, 100).all()


def test_position_units_usd_quote():
    units, risk = position_units(10_000, 0.005, 1.1000, 1.0900, conv=1.0)
    assert risk == pytest.approx(50)
    assert units == pytest.approx(5000)


def test_position_units_jpy_quote():
    conv = quote_to_account_rate("USDJPY", "USD", lambda p: None, 150.0)
    units, _ = position_units(10_000, 0.005, 150.0, 148.5, conv)
    # rugi di stop = units * 1.5 JPY / 150 = 50 USD
    assert units * 1.5 / 150 == pytest.approx(50)


def test_convert_rate_via_usd():
    prices = {"EURUSD": 1.10, "USDIDR": 16000.0}
    rate = convert_rate("EUR", "IDR", prices.get)
    assert rate == pytest.approx(1.10 * 16000)


def test_currency_exposure():
    exp = currency_exposure([{"pair": "EURUSD", "side": "long"}, {"pair": "GBPUSD", "side": "long"},
                             {"pair": "USDJPY", "side": "short"}])
    assert exp["USD"] == -3 and exp["EUR"] == 1 and exp["JPY"] == 1


def _sig(pair="EURUSD", action="BUY", price=1.10, stop=1.09):
    return Signal(pair=pair, action=action, price=price, stop=stop, atr=0.003, trend_score=1.0)


def test_risk_blocks_correlated_usd_exposure(cfg):
    rm = RiskManager(cfg)
    pos = [{"pair": p, "side": "long", "risk_amount": 50, "notional": 0} for p in ("GBPUSD", "AUDUSD", "NZDUSD")]
    acct = {"equity": 10_000, "peak_equity": 10_000, "day_start_equity": 10_000}
    d = rm.evaluate(_sig(), acct, pos, lambda p: None)
    assert not d.approved and "Eksposur" in d.reasons[-1]


def test_risk_kill_switch_and_daily_limit(cfg):
    rm = RiskManager(cfg)
    d = rm.evaluate(_sig(), {"equity": 7_900, "peak_equity": 10_000, "day_start_equity": 7_900}, [], lambda p: None)
    assert not d.approved and "KILL-SWITCH" in d.reasons[0]
    d = rm.evaluate(_sig(), {"equity": 9_700, "peak_equity": 10_000, "day_start_equity": 10_000}, [], lambda p: None)
    assert not d.approved and "harian" in d.reasons[0]


def test_risk_news_blackout(cfg):
    from datetime import datetime, timedelta, timezone
    rm = RiskManager(cfg)
    ev = [{"time": datetime.now(timezone.utc) + timedelta(hours=2), "currency": "USD", "impact": "High", "title": "NFP"}]
    d = rm.evaluate(_sig(), {"equity": 10_000, "peak_equity": 10_000, "day_start_equity": 10_000}, [],
                    lambda p: None, events=ev)
    assert not d.approved and "Blackout" in d.reasons[0]


def test_risk_approves_and_caps_leverage(cfg):
    rm = RiskManager(cfg)
    acct = {"equity": 10_000, "peak_equity": 10_000, "day_start_equity": 10_000}
    d = rm.evaluate(_sig(stop=1.0995), acct, [], lambda p: None)  # stop sangat dekat -> ukuran besar
    assert d.approved
    assert d.units * 1.10 <= cfg["risk"]["max_leverage"] * 10_000 + 1


def test_backtest_enters_next_open_and_charges_costs(cfg):
    df = synthetic_ohlc(1500, seed=3)
    params = cfg["strategy"]["default_params"]
    res = run_backtest("EURUSD", df, cfg, params)
    f = compute_features(df, cfg["strategy"], params)
    assert res.trades, "harus ada trade pada data sintetis bertren"
    t = res.trades[0]
    i = df.index.get_loc(t.entry_time)
    sig_row = f.iloc[i - 1]
    assert sig_row["long_entry"] or sig_row["short_entry"]  # sinyal di bar sebelumnya (tanpa lookahead)
    cost = (1.0 / 2 + cfg["costs"]["slippage_pips"]) * 0.0001
    expected = df["open"].iloc[i] + (cost if t.side == "long" else -cost)
    assert t.entry == pytest.approx(expected)


def test_backtest_no_lookahead_future_changes(cfg):
    """Mengubah data SETELAH titik t tidak boleh mengubah trade yang masuk sebelum t."""
    df = synthetic_ohlc(1500, seed=5)
    params = cfg["strategy"]["default_params"]
    a = run_backtest("EURUSD", df, cfg, params, end=df.index[1000])
    df2 = df.copy()
    df2.iloc[1001:, :] = df2.iloc[1001:, :] * 1.3
    b = run_backtest("EURUSD", df2, cfg, params, end=df.index[1000])
    assert [x.entry_time for x in a.trades] == [x.entry_time for x in b.trades]
    assert a.metrics["total_return"] == pytest.approx(b.metrics["total_return"])


def test_walk_forward_runs(cfg):
    df = synthetic_ohlc(2600, seed=11)
    cfg["research"]["train_years"] = 3
    wf = walk_forward("EURUSD", df, cfg)
    assert wf["windows"] and "trades" in wf["oos_metrics"]
    assert set(wf["final_params"]) == {"entry_lookback", "exit_lookback", "stop_atr"}


def test_latest_signal_exit_for_open_long(cfg):
    df = synthetic_ohlc(800, seed=2)
    df.iloc[-1, df.columns.get_loc("close")] = df["low"].iloc[-30:].min() * 0.95
    df.iloc[-1, df.columns.get_loc("low")] = df["close"].iloc[-1]
    s = latest_signal("EURUSD", df, cfg["strategy"], cfg["strategy"]["default_params"], position_side="long")
    assert s.action == "EXIT_LONG"


def test_clean_ohlc_removes_spike_and_weekend():
    idx = pd.bdate_range("2024-01-01", periods=200, tz="UTC")
    close = 1.10 + np.cumsum(np.random.default_rng(0).normal(0, 0.001, 200))
    df = pd.DataFrame({"open": close, "high": close + 0.001, "low": close - 0.001, "close": close}, index=idx)
    df.iloc[100] = df.iloc[100] * 0.96  # tick palsu
    out = clean_ohlc(df)
    assert idx[100] not in out.index and len(out) == 199
