"""Strategi: Trend-Following Breakout dengan filter momentum multi-horizon.

Dasar riset (lihat docs/RESEARCH.md):
  * Time-series momentum / trend-following adalah salah satu sumber return FX
    yang paling konsisten terdokumentasi (Moskowitz-Ooi-Pedersen 2012; Menkhoff et al. 2012).
  * Breakout channel (Donchian) + trailing stop berbasis ATR = implementasi klasik
    trend-following yang sederhana, transparan, dan memiliki sedikit parameter.
  * Filter volatilitas ekstrem & blackout berita untuk mengurangi risiko gap.

Aturan:
  trend_score = rata-rata tanda dari 4 komponen: momentum 3, 6, 12 bulan dan EMA50 vs EMA200
                -> nilai -1 .. +1 (multi-horizon, parameter "bulat" dari literatur, tidak dioptimasi)
  BUY  : close menembus high Donchian(entry) DAN trend_score >= +min_trend_score
  SELL : close menembus low  Donchian(entry) DAN trend_score <= -min_trend_score
  Stop awal  : stop_atr x ATR dari harga masuk
  Trailing   : chandelier (close ekstrem sejak masuk -/+ stop_atr x ATR), hanya mengetat
  Keluar     : close menembus channel lawan Donchian(exit), skor tren berbalik (<=0 untuk BUY,
               >=0 untuk SELL), atau stop tersentuh. Tanpa target profit tetap (biarkan profit berjalan).
  Ukuran     : dipotong 50% bila ATR20/ATR100 > 2 (rezim volatilitas ekstrem).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import indicators as ind


@dataclass
class Signal:
    pair: str
    action: str  # BUY | SELL | HOLD | EXIT_LONG | EXIT_SHORT
    price: float
    stop: float | None = None
    atr: float | None = None
    trend_score: float = 0.0
    confidence: float = 0.0
    params: dict = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    bar_time: str = ""
    size_mult: float = 1.0

    def to_dict(self) -> dict:
        return {
            "pair": self.pair, "action": self.action, "price": self.price, "stop": self.stop,
            "atr": self.atr, "trend_score": self.trend_score, "confidence": self.confidence,
            "params": self.params, "reasons": self.reasons, "bar_time": self.bar_time,
            "size_mult": self.size_mult,
        }


def compute_features(df: pd.DataFrame, scfg: dict, params: dict) -> pd.DataFrame:
    out = df.copy()
    c = out["close"]
    out["ema_fast"] = ind.ema(c, scfg["fast_ema"])
    out["ema_trend"] = ind.ema(c, scfg["trend_ema"])
    out["mom_s"] = c / c.shift(scfg["mom_short"]) - 1
    out["mom_m"] = c / c.shift(scfg["mom_mid"]) - 1
    out["mom_l"] = c / c.shift(scfg["mom_long"]) - 1
    comps = pd.concat(
        [
            np.sign(out["mom_s"]),
            np.sign(out["mom_m"]),
            np.sign(out["mom_l"]),
            np.sign(out["ema_fast"] - out["ema_trend"]),
        ],
        axis=1,
    )
    out["trend_score"] = comps.mean(axis=1, skipna=False)
    out["atr"] = ind.atr(out, scfg["atr_period"])
    out["atr_pct"] = out["atr"].rolling(252, min_periods=60).rank(pct=True)
    out["vol_ratio"] = out["atr"] / ind.atr(out, 100)
    out["adx"] = ind.adx(out, 14)
    out["dc_up"], out["dc_lo"] = ind.donchian(out, int(params["entry_lookback"]))
    out["dcx_up"], out["dcx_lo"] = ind.donchian(out, int(params["exit_lookback"]))
    vol_ok = out["atr_pct"].fillna(0.5) <= scfg["max_atr_percentile"]
    th = scfg["min_trend_score"]
    out["long_entry"] = (c > out["dc_up"]) & (out["trend_score"] >= th) & vol_ok
    out["short_entry"] = (c < out["dc_lo"]) & (out["trend_score"] <= -th) & vol_ok
    out["long_exit"] = (c < out["dcx_lo"]) | (out["trend_score"] <= 0)
    out["short_exit"] = (c > out["dcx_up"]) | (out["trend_score"] >= 0)
    out["size_mult"] = np.where(out["vol_ratio"] > scfg.get("vol_ratio_halve", 2.0), 0.5, 1.0)
    return out


def latest_signal(pair: str, df: pd.DataFrame, scfg: dict, params: dict,
                  position_side: str | None = None) -> Signal:
    """Sinyal pada bar TERAKHIR YANG SUDAH TUTUP.

    position_side: None (flat) | "long" | "short" — posisi yang sedang terbuka.
    """
    f = compute_features(df, scfg, params)
    row = f.iloc[-1]
    price = float(row["close"])
    a = float(row["atr"]) if pd.notna(row["atr"]) else None
    ts = float(row["trend_score"]) if pd.notna(row["trend_score"]) else 0.0
    sig = Signal(pair=pair, action="HOLD", price=price, atr=a, trend_score=ts, params=dict(params),
                 bar_time=str(f.index[-1]))
    reasons = sig.reasons
    reasons.append(f"Skor tren {ts:+.2f} (momentum 3/6/12 bulan + EMA{scfg['fast_ema']} vs EMA{scfg['trend_ema']})")
    if pd.notna(row.get("adx")):
        reasons.append(f"ADX {row['adx']:.1f} ({'trending' if row['adx'] >= 25 else 'lemah/ranging'})")
    if a is None:
        reasons.append("Data belum cukup untuk ATR")
        return sig

    if position_side == "long" and bool(row["long_exit"]):
        sig.action = "EXIT_LONG"
        reasons.append(f"Close {price:.5f} di bawah low {params['exit_lookback']} bar atau tren tidak lagi naik -> tutup BUY")
        return sig
    if position_side == "short" and bool(row["short_exit"]):
        sig.action = "EXIT_SHORT"
        reasons.append(f"Close {price:.5f} di atas high {params['exit_lookback']} bar atau tren tidak lagi turun -> tutup SELL")
        return sig
    if position_side:
        reasons.append("Posisi masih valid, pertahankan (trailing stop dikelola terpisah)")
        return sig

    if bool(row["long_entry"]):
        sig.action = "BUY"
        sig.stop = price - params["stop_atr"] * a
        reasons.append(f"Breakout di atas high {params['entry_lookback']} bar ({row['dc_up']:.5f})")
    elif bool(row["short_entry"]):
        sig.action = "SELL"
        sig.stop = price + params["stop_atr"] * a
        reasons.append(f"Breakdown di bawah low {params['entry_lookback']} bar ({row['dc_lo']:.5f})")
    else:
        if pd.notna(row["atr_pct"]) and row["atr_pct"] > scfg["max_atr_percentile"]:
            reasons.append("Volatilitas ekstrem — entry ditunda")
        reasons.append("Belum ada setup breakout searah tren")
    sig.size_mult = float(row["size_mult"]) if pd.notna(row.get("size_mult")) else 1.0
    if sig.action in ("BUY", "SELL") and sig.size_mult < 1:
        reasons.append("Volatilitas jangka pendek > 2x normal — ukuran posisi dipotong 50%")
    if sig.action in ("BUY", "SELL"):
        adx_bonus = min(max((float(row["adx"]) - 20) / 30, 0), 1) if pd.notna(row["adx"]) else 0
        sig.confidence = round(0.6 * abs(ts) + 0.4 * adx_bonus, 2)
    return sig


def trailing_stop(df: pd.DataFrame, side: str, entry_time, current_stop: float, scfg: dict,
                  params: dict) -> float:
    """Stop chandelier yang hanya bergerak searah keuntungan."""
    sub = df[df.index >= pd.Timestamp(entry_time)] if entry_time is not None else df.tail(1)
    if sub.empty:
        return current_stop
    a = float(ind.atr(df, scfg["atr_period"]).iloc[-1])
    if side == "long":
        cand = float(sub["close"].max()) - params["stop_atr"] * a
        return max(current_stop, cand)
    cand = float(sub["close"].min()) + params["stop_atr"] * a
    return min(current_stop, cand)
