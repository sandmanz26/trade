"""Backtester bar-demi-bar + validasi walk-forward.

Asumsi realistis:
  * Sinyal dihitung saat bar ditutup, eksekusi di OPEN bar berikutnya.
  * Biaya: setengah spread + slippage di setiap sisi (masuk & keluar).
  * Jika high & low bar sama-sama menyentuh stop dan target, diasumsikan STOP dulu (konservatif).
  * Gap melewati stop -> keluar di harga open (bukan di harga stop).
  * Ukuran posisi: risiko tetap (fixed-fractional) dari ekuitas saat masuk.
  * Carry/swap: selisih suku bunga historis (BIS) searah posisi, dikurangi markup broker tahunan.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import pip_size
from .strategy import compute_features


@dataclass
class Trade:
    side: str
    entry_time: pd.Timestamp
    entry: float
    stop0: float
    exit_time: pd.Timestamp | None = None
    exit: float | None = None
    r: float = 0.0
    pnl_pct: float = 0.0
    reason: str = ""


@dataclass
class BacktestResult:
    pair: str
    params: dict
    trades: list[Trade]
    equity: pd.Series
    metrics: dict = field(default_factory=dict)

    def trades_frame(self) -> pd.DataFrame:
        return pd.DataFrame([t.__dict__ for t in self.trades])


def _to_ts(x, tz="UTC"):
    if x is None:
        return None
    t = pd.Timestamp(x)
    return t.tz_localize(tz) if t.tzinfo is None else t.tz_convert(tz)


def run_backtest(pair: str, df: pd.DataFrame, cfg: dict, params: dict, start=None, end=None,
                 risk: float | None = None, carry_annual_long=0.0,
                 features: pd.DataFrame | None = None) -> BacktestResult:
    scfg = cfg["strategy"]
    risk = cfg["risk"]["risk_per_trade"] if risk is None else risk
    pip = pip_size(pair)
    sp = cfg["costs"]["spread_pips"].get(pair, cfg["costs"]["spread_pips"].get("default", 1.5))
    cost = (sp / 2 + cfg["costs"]["slippage_pips"]) * pip  # per sisi
    tp_r = float(scfg.get("take_profit_r", 0) or 0)
    swap_markup = float(cfg["costs"].get("swap_markup_annual", 0.01))

    f = features if features is not None else compute_features(df, scfg, params)
    start, end = _to_ts(start), _to_ts(end)
    idx = f.index
    o, h, l, c = (f[k].to_numpy() for k in ("open", "high", "low", "close"))
    atr = f["atr"].to_numpy()
    carry_arr = None
    if isinstance(carry_annual_long, pd.Series):
        carry_arr = carry_annual_long.reindex(f.index, method="ffill").fillna(0.0).to_numpy()
    elif carry_annual_long:
        carry_arr = np.full(len(f), float(carry_annual_long))
    le, se = f["long_entry"].to_numpy(), f["short_entry"].to_numpy()
    lx, sx = f["long_exit"].to_numpy(), f["short_exit"].to_numpy()

    equity = 1.0
    eq_curve = np.full(len(f), np.nan)
    trades: list[Trade] = []
    pos: Trade | None = None
    units = 0.0          # eksposur: perubahan ekuitas per 1.0 pergerakan harga
    stop = tp = 0.0
    extreme = 0.0
    pending: str | None = None   # "BUY"/"SELL"/"EXIT" untuk dieksekusi di open berikutnya
    last_mark = 0.0

    def in_window(t):
        return (start is None or t >= start) and (end is None or t < end)

    def close_pos(t, px, reason):
        nonlocal pos, equity, units
        d = 1 if pos.side == "long" else -1
        fill = px - d * cost
        equity += units * d * (fill - last_mark)
        pos.exit_time, pos.exit, pos.reason = t, fill, reason
        pos.r = d * (fill - pos.entry) / abs(pos.entry - pos.stop0)
        pos.pnl_pct = units * d * (fill - pos.entry)  # aproksimasi relatif ekuitas awal
        trades.append(pos)
        pos, units = None, 0.0

    for i in range(len(f)):
        t = idx[i]
        # 1) eksekusi order tertunda di OPEN
        if pending and pos is None and pending in ("BUY", "SELL") and not math.isnan(atr[i - 1]):
            d = 1 if pending == "BUY" else -1
            fill = o[i] + d * cost
            dist = params["stop_atr"] * atr[i - 1]
            pos = Trade("long" if d == 1 else "short", t, fill, fill - d * dist)
            stop = pos.stop0
            tp = fill + d * tp_r * dist if tp_r > 0 else 0.0
            units = risk * equity / dist
            extreme = fill
            last_mark = fill
        elif pending == "EXIT" and pos is not None:
            close_pos(t, o[i], "channel exit")
        pending = None

        # 2) cek stop / target intrabar
        if pos is not None:
            d = 1 if pos.side == "long" else -1
            if d == 1 and o[i] <= stop:
                close_pos(t, o[i], "gap stop")
            elif d == -1 and o[i] >= stop:
                close_pos(t, o[i], "gap stop")
            elif (d == 1 and l[i] <= stop) or (d == -1 and h[i] >= stop):
                close_pos(t, stop, "stop")
            elif tp and ((d == 1 and h[i] >= tp) or (d == -1 and l[i] <= tp)):
                close_pos(t, tp, "take profit")

        # 3) mark-to-market + carry + update trailing di close
        if pos is not None:
            d = 1 if pos.side == "long" else -1
            equity += units * d * (c[i] - last_mark)
            last_mark = c[i]
            if carry_arr is not None:
                # swap harian: selisih suku bunga searah posisi, dikurangi markup broker (selalu biaya)
                notional = units * c[i]
                equity += notional * (d * carry_arr[i] - swap_markup) / 365.0
            if not math.isnan(atr[i]):
                if d == 1:
                    extreme = max(extreme, c[i])
                    stop = max(stop, extreme - params["stop_atr"] * atr[i])
                else:
                    extreme = min(extreme, c[i])
                    stop = min(stop, extreme + params["stop_atr"] * atr[i])
            if end is not None and i + 1 < len(f) and idx[i + 1] >= end:
                close_pos(t, c[i], "akhir jendela uji")
            elif (d == 1 and lx[i]) or (d == -1 and sx[i]):
                pending = "EXIT"
        elif in_window(t) and i + 1 < len(f) and (end is None or idx[i + 1] < end):
            if le[i]:
                pending = "BUY"
            elif se[i]:
                pending = "SELL"
        eq_curve[i] = equity

    if pos is not None:
        close_pos(idx[-1], c[-1], "akhir data")
        eq_curve[-1] = equity

    eq = pd.Series(eq_curve, index=idx).ffill().fillna(1.0)
    if start is not None:
        eq = eq[eq.index >= start]
    if end is not None:
        eq = eq[eq.index < end]
    res = BacktestResult(pair, dict(params), trades, eq)
    res.metrics = compute_metrics(eq, trades)
    return res


def compute_metrics(eq: pd.Series, trades: list[Trade]) -> dict:
    m: dict = {"trades": len(trades)}
    if len(eq) < 2:
        return m
    eq = eq / eq.iloc[0]
    rets = eq.pct_change().dropna()
    years = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    m["total_return"] = float(eq.iloc[-1] - 1)
    m["cagr"] = float(eq.iloc[-1] ** (1 / years) - 1) if eq.iloc[-1] > 0 else -1.0
    m["max_drawdown"] = float((eq / eq.cummax() - 1).min())
    sd = rets.std()
    m["sharpe"] = float(rets.mean() / sd * np.sqrt(260)) if sd > 0 else 0.0
    rs = np.array([t.r for t in trades])
    if len(rs):
        wins, losses = rs[rs > 0], rs[rs <= 0]
        m["win_rate"] = float(len(wins) / len(rs))
        m["avg_r"] = float(rs.mean())
        m["profit_factor"] = float(wins.sum() / -losses.sum()) if losses.sum() < 0 else float("inf")
        m["sqn"] = float(rs.mean() / rs.std() * np.sqrt(len(rs))) if rs.std() > 0 else 0.0
        m["best_r"], m["worst_r"] = float(rs.max()), float(rs.min())
    else:
        m.update(win_rate=0.0, avg_r=0.0, profit_factor=0.0, sqn=0.0)
    return m


def param_grid(cfg: dict) -> list[dict]:
    g = cfg["strategy"]["grid"]
    keys = list(g.keys())
    combos = []
    for vals in itertools.product(*(g[k] for k in keys)):
        p = dict(zip(keys, vals))
        if p.get("exit_lookback", 0) >= p.get("entry_lookback", 1e9):
            continue
        combos.append(p)
    return combos


def walk_forward(pair: str, df: pd.DataFrame, cfg: dict, carry_annual_long=0.0) -> dict:
    """Optimasi di jendela latih, uji di jendela berikutnya (out-of-sample), lalu geser.

    Return: ringkasan OOS gabungan, parameter terpilih per jendela, dan parameter final
    (dioptimasi pada jendela latih terakhir) untuk dipakai live.
    """
    rcfg = cfg["research"]
    grid = param_grid(cfg)
    feats = {tuple(sorted(p.items())): compute_features(df, cfg["strategy"], p) for p in grid}
    first = df.index[0] + pd.DateOffset(days=380)  # warmup indikator ~1 tahun
    last = df.index[-1]
    train, test = pd.DateOffset(years=rcfg["train_years"]), pd.DateOffset(years=rcfg["test_years"])

    def score(m):
        # SQN (rata-rata R / std R * sqrt(n)) menghukum sampel kecil & hasil tidak stabil
        return m.get("sqn", -9) if m.get("trades", 0) >= 5 else -9

    windows, oos_trades, oos_rets = [], [], []
    t0 = first
    while t0 + train < last:
        tr_end = t0 + train
        te_end = min(tr_end + test, last + pd.Timedelta(days=1))
        best, best_s = None, -1e9
        for p in grid:
            m = run_backtest(pair, df, cfg, p, t0, tr_end, carry_annual_long=carry_annual_long,
                             features=feats[tuple(sorted(p.items()))]).metrics
            s = score(m)
            if s > best_s:
                best, best_s = p, s
        oos = run_backtest(pair, df, cfg, best, tr_end, te_end, carry_annual_long=carry_annual_long,
                           features=feats[tuple(sorted(best.items()))])
        windows.append({"train_start": str(t0.date()), "test_start": str(tr_end.date()),
                        "test_end": str(te_end.date()), "params": best, "train_sqn": round(best_s, 2),
                        "oos": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in oos.metrics.items()}})
        oos_trades += oos.trades
        oos_rets.append(oos.equity.pct_change().dropna())
        t0 = t0 + test

    if oos_rets:
        r = pd.concat(oos_rets).sort_index()
        r = r[~r.index.duplicated()]
        oos_eq = (1 + r).cumprod()
    else:
        oos_eq = pd.Series([1.0, 1.0], index=[df.index[0], df.index[-1]])
    oos_metrics = compute_metrics(oos_eq, oos_trades)

    # parameter final: optimasi pada jendela latih terbaru
    final_start = max(first, last - train)
    final, final_s = cfg["strategy"]["default_params"], -1e9
    for p in grid:
        m = run_backtest(pair, df, cfg, p, final_start, None, carry_annual_long=carry_annual_long,
                         features=feats[tuple(sorted(p.items()))]).metrics
        if score(m) > final_s:
            final, final_s = p, score(m)

    # pembanding tanpa optimasi (parameter default) di periode OOS yang sama -> cek bias seleksi
    base = run_backtest(pair, df, cfg, cfg["strategy"]["default_params"],
                        windows[0]["test_start"] if windows else None, None,
                        carry_annual_long=carry_annual_long)
    return {
        "pair": pair, "windows": windows, "oos_metrics": oos_metrics, "oos_equity": oos_eq,
        "baseline_metrics": base.metrics, "final_params": final, "n_trials": len(grid),
    }
