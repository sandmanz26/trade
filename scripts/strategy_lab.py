"""Laboratorium strategi: uji SEKALI varian yang ditetapkan sebelumnya dari literatur (tanpa tuning).

Varian (dibekukan sebelum dijalankan, lihat docs/RESEARCH.md bagian 5):
  A. Dollar carry (Lustig-Roussanov-Verdelhan 2014; Daniel-Hodrick-Lu 2017)
     - Sinyal: rata-rata suku bunga kebijakan 8 negara (EUR,JPY,GBP,AUD,NZD,CAD,NOK,SEK) - suku bunga AS.
     - > 0: long keranjang 8 mata uang vs USD (bobot sama); < 0: short. Rebalance akhir bulan.
     - Target volatilitas 8%/thn (EWMA 60 hari, lag 1 hari). Carry & markup swap 1%/thn dihitung.
  C. TSMOM 12 bulan multi-aset (Moskowitz-Ooi-Pedersen 2012; Hurst-Ooi-Pedersen 2017)
     - Aset: 7 major FX, emas, minyak Brent, S&P500, DAX, Nikkei.
     - Posisi: tanda return 12 bulan, bobot inverse-volatilitas, rebalance bulanan, target 10%/thn.
Biaya: spread per perubahan posisi + markup pembiayaan CFD. Eksekusi: bar berikutnya.
Kriteria lulus (ditetapkan sebelumnya): Sharpe neto penuh >= 0.3 DAN positif di >= 3 dari 4 subperiode.

Jalankan:  python scripts/strategy_lab.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from forex_agent.data import clean_ohlc  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (forex-agent research client)"}
SUBPERIODS = [("2005", "2011"), ("2012", "2015"), ("2016", "2020"), ("2021", "2026")]
OUT = Path(__file__).resolve().parent.parent / "docs" / "strategy_lab_results.json"


def yahoo_close(symbol: str) -> pd.Series:
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                     params={"range": "25y", "interval": "1d"}, headers=UA, timeout=60)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close")},
                      index=pd.to_datetime(res["timestamp"], unit="s", utc=True))
    return clean_ohlc(df)["close"]


def bis_rates(areas: dict[str, str]) -> pd.DataFrame:
    url = ("https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/M." + "+".join(areas.values())
           + "?startPeriod=2000-01&format=csv")
    df = pd.read_csv(url, storage_options=UA) if False else pd.read_csv(
        __import__("io").StringIO(requests.get(url, headers=UA, timeout=60).text))
    inv = {v: k for k, v in areas.items()}
    df = df[df["REF_AREA"].isin(inv)]
    df["ccy"] = df["REF_AREA"].map(inv)
    df["date"] = pd.to_datetime(df["TIME_PERIOD"]).dt.tz_localize("UTC") + pd.offsets.MonthEnd(0)
    return df.pivot_table(index="date", columns="ccy", values="OBS_VALUE").sort_index() / 100.0


def stats(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 50 or r.std() == 0:
        return {"sharpe": None, "ann_ret": None}
    sr = r.mean() / r.std() * math.sqrt(260)
    eq = (1 + r).cumprod()
    return {"sharpe": round(float(sr), 2), "ann_ret": round(float(r.mean() * 260), 4),
            "ann_vol": round(float(r.std() * math.sqrt(260)), 4),
            "max_dd": round(float((eq / eq.cummax() - 1).min()), 4),
            "skew": round(float(r.skew()), 2), "kurt": round(float(r.kurt()), 2), "n_days": int(len(r))}


def deflated_sharpe(sr_ann: float, n_trials: int, n_days: int, skew: float, kurt: float,
                    var_trials_ann: float = 0.25 ** 2) -> float:
    """Deflated Sharpe Ratio (Bailey & Lopez de Prado 2014): prob. Sharpe sebenarnya > 0 setelah koreksi N uji."""
    from statistics import NormalDist
    nd = NormalDist()
    sr = sr_ann / math.sqrt(260)
    v = var_trials_ann / 260
    emc = 0.5772156649
    sr0 = math.sqrt(v) * ((1 - emc) * nd.inv_cdf(1 - 1 / n_trials) + emc * nd.inv_cdf(1 - 1 / (n_trials * math.e)))
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt + 3 - 1) / 4 * sr ** 2))
    return round(nd.cdf((sr - sr0) * math.sqrt(n_days - 1) / denom), 3)


def vol_target(raw: pd.Series, target: float) -> pd.Series:
    vol = raw.ewm(span=60, min_periods=40).std() * math.sqrt(260)
    lev = (target / vol).shift(1).clip(upper=5)
    return raw * lev, lev


def variant_a() -> tuple[pd.Series, dict]:
    pairs = {"EUR": "EURUSD=X", "GBP": "GBPUSD=X", "AUD": "AUDUSD=X", "NZD": "NZDUSD=X",
             "JPY": "USDJPY=X", "CAD": "USDCAD=X", "NOK": "USDNOK=X", "SEK": "USDSEK=X"}
    spread_bp = {"EUR": 1.0, "GBP": 1.2, "AUD": 1.3, "NZD": 2.0, "JPY": 1.0, "CAD": 1.5, "NOK": 6.0, "SEK": 6.0}
    rets = {}
    for ccy, sym in pairs.items():
        c = yahoo_close(sym)
        r = np.log(c).diff()
        rets[ccy] = r if sym.startswith(ccy) else -r  # return mata uang asing vs USD
    R = pd.DataFrame(rets).dropna()
    rates = bis_rates({"USD": "US", "EUR": "XM", "GBP": "GB", "AUD": "AU", "NZD": "NZ", "JPY": "JP",
                       "CAD": "CA", "NOK": "NO", "SEK": "SE"})
    rd = rates.reindex(R.index, method="ffill")
    foreign = [c for c in pairs]
    signal_m = (rates[foreign].mean(axis=1) - rates["USD"])
    # sinyal diketahui di akhir bulan m -> dipakai mulai hari dagang pertama setelahnya
    sig = np.sign(signal_m).reindex(R.index, method="ffill").shift(1)
    diff_daily = (rd[foreign].sub(rd["USD"], axis=0)).mean(axis=1) / 260
    raw = sig * R.mean(axis=1) + sig * diff_daily - 0.01 / 260  # harga + carry - markup swap
    port, lev = vol_target(raw, 0.08)
    flips = sig.diff().abs().fillna(0) / 2  # 1 = flip penuh (tutup + buka)
    cost = flips * lev * 2 * np.mean(list(spread_bp.values())) / 1e4
    lev_change = lev.diff().abs().fillna(0) * np.mean(list(spread_bp.values())) / 1e4 / 2
    net = (port - cost - lev_change).dropna()
    return net, {"long_usd_share_since_2017": round(float((sig["2017":] < 0).mean()), 2)}


def variant_c() -> pd.Series:
    assets = {"EURUSD=X": 1.0, "GBPUSD=X": 1.2, "USDJPY=X": 1.0, "AUDUSD=X": 1.3, "USDCAD=X": 1.5,
              "USDCHF=X": 1.5, "NZDUSD=X": 2.0, "GC=F": 3.0, "BZ=F": 5.0, "^GSPC": 2.0, "^GDAXI": 2.0, "^N225": 3.0}
    idx_like = {"^GSPC", "^GDAXI", "^N225"}
    rets, costs = {}, {}
    for sym, bp in assets.items():
        c = yahoo_close(sym)
        r = np.log(c).diff()
        if sym in idx_like:
            r = r + 0.02 / 260 - 0.03 / 260  # + dividen ~2% - pembiayaan ~3% (aproksimasi excess return)
        rets[sym], costs[sym] = r, bp
    R = pd.DataFrame(rets).dropna(how="all")
    ym = R.index.year * 100 + R.index.month
    is_me = pd.Series(ym, index=R.index) != pd.Series(ym, index=R.index).shift(-1)
    me2d = np.repeat(is_me.values[:, None], R.shape[1], axis=1)
    px = R.fillna(0).cumsum()
    mom = px - px.shift(252)
    sig = np.sign(mom).where(me2d).ffill().shift(1)
    vol = R.ewm(span=60, min_periods=40).std() * math.sqrt(260)
    w = (sig * (0.40 / vol).shift(1)).where(sig.notna())
    w = w.where(R.notna(), 0).fillna(0)
    w_m = w.where(me2d).ffill().shift(1).fillna(0)  # rebalance bulanan
    n = R.notna().sum(axis=1).clip(lower=1)
    raw = (w_m * R.fillna(0)).sum(axis=1) / n
    cost_raw = (w_m.diff().abs().fillna(0) * pd.Series(costs) / 1e4).sum(axis=1) / n
    cfd_markup = (w_m.abs()[list(idx_like)].sum(axis=1) * 0.025 / 260) / n
    raw_net = raw - cost_raw - cfd_markup
    port, _ = vol_target(raw_net, 0.10)
    return port.dropna()


def main():
    n_trials_total = 2 + 6 + 2  # TSMOM benchmark + 6 grid Donchian (walk-forward) + 2 varian ini (dicatat jujur)
    results = {"n_trials_counted": n_trials_total, "variants": {}}
    import os
    only = os.environ.get("ONLY")
    for name, fn in (("A_dollar_carry", variant_a), ("C_multi_asset_tsmom", variant_c)):
        if only and only not in name:
            continue
        out = fn()
        r, extra = (out if isinstance(out, tuple) else (out, {}))
        full = stats(r["2005":])
        subs = {f"{a}-{b}": stats(r[a:b]) for a, b in SUBPERIODS}
        pos = sum(1 for s in subs.values() if (s.get("sharpe") or -1) > 0)
        passed = (full.get("sharpe") or -1) >= 0.3 and pos >= 3
        dsr = deflated_sharpe(full["sharpe"], n_trials_total, full["n_days"], full["skew"], full["kurt"]) \
            if full.get("sharpe") is not None else None
        results["variants"][name] = {"full_2005_2026": full, "subperiods": subs, "positive_subperiods": pos,
                                     "deflated_sharpe_prob": dsr, "passed_prespecified_rule": passed, **extra}
        print(name, json.dumps(results["variants"][name], indent=1))
    OUT.write_text(json.dumps(results, indent=2))
    print("disimpan:", OUT)


if __name__ == "__main__":
    main()
