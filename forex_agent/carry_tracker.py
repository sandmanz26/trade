"""Pelacak PROSPEKTIF strategi carry (portofolio bayangan — tidak menaruh order sungguhan).

Mengapa prospektif? Backtest pada data yang sama sudah dipakai untuk menolak/menilai strategi;
satu-satunya bukti baru yang jujur adalah kinerja KE DEPAN, dihitung dengan biaya swap broker Anda.

Aturan (identik dengan sleeve carry varian B yang dibekukan, docs/RESEARCH.md §4.3):
  * Universe: EUR, GBP, AUD, NZD, JPY, CAD, NOK, SEK vs USD.
  * Rebalance pada hari dagang pertama tiap bulan (dan saat pelacakan dimulai).
  * Sinyal: suku bunga kebijakan (BIS) negara i - suku bunga AS.
  * Bobot: ranking cross-sectional, di-demean (netral-dolar), sum|w| = 2.
  * Skala: target volatilitas 8%/thn (EWMA 60 hari dari bobot baru atas return 1 tahun terakhir), leverage maks 5x.
  * Biaya: spread penuh atas perubahan eksposur saat rebalance + swap harian (tabel broker Anda bila ada).
  * Tidak ada backfill: NAV dimulai 1,0 pada tanggal mulai.
Kriteria evaluasi (ditetapkan sebelumnya): setelah >= 24 bulan, Sharpe neto >= 0,3 dan max drawdown > -20%.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import split_pair
from .data import get_history
from .research import fetch_policy_rates

CCY_PAIR = {"EUR": "EURUSD", "GBP": "GBPUSD", "AUD": "AUDUSD", "NZD": "NZDUSD",
            "JPY": "USDJPY", "CAD": "USDCAD", "NOK": "USDNOK", "SEK": "USDSEK"}
SPREAD_BP = {"EUR": 1.0, "GBP": 1.2, "AUD": 1.3, "NZD": 2.0, "JPY": 1.0, "CAD": 1.5, "NOK": 6.0, "SEK": 6.0}
TARGET_VOL, MAX_LEV = 0.08, 5.0
EVAL_MIN_MONTHS, EVAL_MIN_SHARPE, EVAL_MAX_DD = 24, 0.3, -0.20


def foreign_vs_usd(pair_close: pd.Series, ccy: str) -> pd.Series:
    """Kurs USD per 1 unit mata uang asing."""
    return pair_close if CCY_PAIR[ccy].startswith(ccy) else 1.0 / pair_close


def rank_weights(signal: dict[str, float]) -> dict[str, float]:
    s = pd.Series(signal, dtype=float).dropna()
    if len(s) < 3:
        return {}
    r = s.rank()
    w = r - r.mean()
    tot = w.abs().sum()
    return {} if tot == 0 else (w / tot * 2).to_dict()


def swap_table(cfg: dict, rates: dict, broker=None) -> dict[str, dict]:
    """Swap tahunan (desimal, + = diterima) untuk LONG/SHORT tiap pair, beserta sumbernya.

    Prioritas: (1) override manual di config `carry_tracker.swap_overrides` (dalam %/thn),
    (2) tabel swap broker (MT5/OANDA), (3) model: selisih suku bunga BIS dikurangi markup.
    """
    overrides = (cfg.get("carry_tracker") or {}).get("swap_overrides") or {}
    from_broker = {}
    if broker is not None and hasattr(broker, "get_swap_rates"):
        try:
            from_broker = broker.get_swap_rates(list(CCY_PAIR.values())) or {}
        except Exception:  # noqa: BLE001
            from_broker = {}
    markup = float(cfg["costs"].get("swap_markup_annual", 0.01))
    out = {}
    for pair in CCY_PAIR.values():
        if pair in overrides:
            o = overrides[pair]
            out[pair] = {"long": float(o["long"]) / 100, "short": float(o["short"]) / 100, "source": "config (manual)"}
        elif pair in from_broker and from_broker[pair].get("long") is not None:
            out[pair] = {**from_broker[pair], "source": f"broker ({broker.name})"}
        else:
            base, quote = split_pair(pair)
            rb, rq = (rates.get(base) or {}).get("rate"), (rates.get(quote) or {}).get("rate")
            if rb is None or rq is None:
                out[pair] = {"long": -markup, "short": -markup, "source": "model (suku bunga tidak tersedia)"}
            else:
                diff = (rb - rq) / 100
                out[pair] = {"long": diff - markup, "short": -diff - markup,
                             "source": f"model BIS - markup {markup:.1%}"}
    return out


def _swap_for_exposure(ccy: str, exposure: float, table: dict) -> float:
    """Swap tahunan untuk eksposur mata uang asing (positif = long asing vs USD)."""
    pair = CCY_PAIR[ccy]
    long_pair = (exposure > 0) == pair.startswith(ccy)
    return table[pair]["long" if long_pair else "short"]


class CarryTracker:
    def __init__(self, cfg: dict, journal, broker=None):
        self.cfg, self.j, self.broker = cfg, journal, broker

    # ------------------------------------------------------------- data
    def _prices(self) -> pd.DataFrame:
        cols = {}
        for ccy, pair in CCY_PAIR.items():
            df = get_history(pair, self.cfg)
            cols[ccy] = foreign_vs_usd(df["close"], ccy)
        S = pd.DataFrame(cols).dropna()
        today = pd.Timestamp.now(tz="UTC").normalize()
        return S[S.index.normalize() < today]  # hanya bar yang sudah tutup

    def state(self) -> dict | None:
        return self.j.get("carry_track")

    def history(self) -> list[dict]:
        return self.j.get("carry_track_history", [])

    # ------------------------------------------------------------- inti
    def _rebalance(self, S: pd.DataFrame, upto: pd.Timestamp, st: dict, rates: dict, table: dict) -> dict:
        usd = (rates.get("USD") or {}).get("rate")
        signal = {c: rates[c]["rate"] - usd for c in CCY_PAIR if usd is not None and c in rates}
        w = rank_weights(signal)
        R = np.log(S[S.index <= upto]).diff().tail(260)
        unscaled = (R * pd.Series(w)).sum(axis=1)
        vol = float(unscaled.ewm(span=60, min_periods=40).std().iloc[-1] * math.sqrt(260)) if len(unscaled) > 40 else float("nan")
        lev = min(MAX_LEV, TARGET_VOL / vol) if vol and vol > 0 and not math.isnan(vol) else 1.0
        new_exp = {c: w.get(c, 0.0) * lev for c in CCY_PAIR}
        old_exp = st.get("exposures", {})
        cost = sum(abs(new_exp[c] - old_exp.get(c, 0.0)) * SPREAD_BP[c] / 1e4 for c in CCY_PAIR)
        st["nav"] *= (1 - cost)
        st["exposures"] = new_exp
        st["rebalance_month"] = f"{upto:%Y-%m}"
        st["last_rebalance"] = {"date": str(upto.date()), "signal_pct": {k: round(v, 3) for k, v in signal.items()},
                                "leverage": round(lev, 2), "est_vol": round(vol, 4) if not math.isnan(vol) else None,
                                "cost": round(cost, 6),
                                "swap_annual": {c: round(_swap_for_exposure(c, new_exp[c] or 1e-9, table), 4)
                                                for c in CCY_PAIR},
                                "swap_sources": sorted({v["source"] for v in table.values()})}
        return st

    def update(self, start_if_missing: bool = True) -> dict | None:
        st = self.state()
        if st is None and not start_if_missing:
            return None
        S = self._prices()
        if len(S) < 300:
            raise RuntimeError("Data harga belum cukup untuk pelacak carry")
        rates = fetch_policy_rates(self.cfg)
        if not isinstance(rates, dict) or "USD" not in rates:
            raise RuntimeError("Suku bunga BIS tidak tersedia")
        table = swap_table(self.cfg, rates, self.broker)
        hist = self.history()
        if st is None:
            start = S.index[-1]
            st = {"start": str(start.date()), "nav": 1.0, "peak": 1.0, "exposures": {},
                  "last_date": str(start.date()), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            st = self._rebalance(S, start, st, rates, table)
            hist.append({"date": str(start.date()), "nav": st["nav"], "price": 0.0, "swap": 0.0,
                         "cost": st["last_rebalance"]["cost"], "event": "mulai + rebalance"})
        last = pd.Timestamp(st["last_date"]).tz_localize("UTC")
        new_days = S.index[S.index > last]
        prev = last
        for d in new_days:
            exp = st["exposures"]
            r = S.loc[d] / S.loc[prev] - 1
            price = float(sum(exp[c] * r[c] for c in CCY_PAIR))
            days = max(1, (d - prev).days)  # akhir pekan -> 3 hari swap
            swap = float(sum(abs(exp[c]) * _swap_for_exposure(c, exp[c], table) for c in CCY_PAIR if exp[c])) * days / 365
            st["nav"] *= (1 + price + swap)
            st["peak"] = max(st["peak"], st["nav"])
            event, cost = "", 0.0
            if f"{d:%Y-%m}" != st["rebalance_month"]:
                before = st["nav"]
                st = self._rebalance(S, d, st, rates, table)
                cost, event = before - st["nav"], "rebalance bulanan"
            hist.append({"date": str(d.date()), "nav": round(st["nav"], 6), "price": round(price, 6),
                         "swap": round(swap, 7), "cost": round(cost, 7), "event": event})
            prev = d
        st["last_date"] = str(prev.date())
        self.j.set("carry_track", st)
        self.j.set("carry_track_history", hist)
        return st

    def reset(self) -> None:
        self.j.set("carry_track", None)
        self.j.set("carry_track_history", [])

    # ------------------------------------------------------------- evaluasi
    def evaluation(self) -> dict:
        hist = pd.DataFrame(self.history())
        if hist.empty:
            return {"status": "belum dimulai"}
        nav = hist.set_index(pd.to_datetime(hist["date"]))["nav"]
        rets = nav.pct_change().dropna()
        months = (nav.index[-1] - nav.index[0]).days / 30.44
        out = {"start": str(nav.index[0].date()), "months": round(months, 1), "nav": round(float(nav.iloc[-1]), 4),
               "total_return": round(float(nav.iloc[-1] - 1), 4),
               "max_drawdown": round(float((nav / nav.cummax() - 1).min()), 4),
               "swap_total": round(float(hist["swap"].sum()), 4), "cost_total": round(float(hist["cost"].sum()), 4)}
        if len(rets) >= 20 and rets.std() > 0:
            sr = float(rets.mean() / rets.std() * math.sqrt(260))
            years = max(months / 12, 1e-9)
            out.update(sharpe=round(sr, 2), sharpe_se=round(math.sqrt((1 + sr ** 2 / 2) / years), 2))
        if months < EVAL_MIN_MONTHS:
            out["verdict"] = (f"Terlalu dini untuk menilai ({months:.0f}/{EVAL_MIN_MONTHS} bulan). "
                              "Jangan mengambil keputusan dari hasil jangka pendek.")
        else:
            ok = out.get("sharpe", -9) >= EVAL_MIN_SHARPE and out["max_drawdown"] > EVAL_MAX_DD
            out["verdict"] = ("LULUS kriteria prospektif — layak dipertimbangkan dengan risiko kecil." if ok
                              else "TIDAK LULUS kriteria prospektif — jangan diperdagangkan.")
        return out
