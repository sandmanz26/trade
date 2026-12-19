"""Pengambilan data harga historis (OHLC) dengan cache lokal.

Sumber default: endpoint chart Yahoo Finance (gratis, tanpa API key).
Broker (OANDA/MT5) juga dapat menjadi sumber data — lihat brokers/.
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
HEADERS = {"User-Agent": "Mozilla/5.0 (forex-agent research client)"}

_INTERVAL = {"D1": "1d", "H1": "60m", "W1": "1wk"}


def yahoo_symbol(pair: str) -> str:
    return f"{pair.upper()}=X"


def fetch_yahoo(pair: str, years: int = 15, timeframe: str = "D1", retries: int = 3) -> pd.DataFrame:
    interval = _INTERVAL.get(timeframe, "1d")
    if interval == "60m":
        rng = "730d"
    else:
        rng = f"{max(1, int(years))}y"
    params = {"range": rng, "interval": interval, "includeAdjustedClose": "false"}
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            r = requests.get(YAHOO_URL.format(symbol=yahoo_symbol(pair)), params=params,
                             headers=HEADERS, timeout=30)
            if r.status_code == 429:
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            df = pd.DataFrame(
                {"open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"]},
                index=pd.to_datetime(res["timestamp"], unit="s", utc=True),
            )
            return clean_ohlc(df, daily=(interval == "1d"))
        except Exception as exc:  # noqa: BLE001 - kita coba ulang
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Gagal mengambil data {pair} dari Yahoo: {last_err}")


def clean_ohlc(df: pd.DataFrame, daily: bool = True) -> pd.DataFrame:
    df = df.dropna().copy()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    if daily and len(df):
        # Bar harian Yahoo distempel 00:00 waktu London (23:00 UTC saat BST) -> normalkan ke tanggal dagang
        df.index = (df.index + pd.Timedelta(hours=3)).normalize()
    df = df[(df[["open", "high", "low", "close"]] > 0).all(axis=1)]
    # Perbaiki bar tidak konsisten (kadang terjadi pada data gratis)
    df["high"] = df[["open", "high", "low", "close"]].max(axis=1)
    df["low"] = df[["open", "high", "low", "close"]].min(axis=1)
    # Buang bar akhir pekan (data gratis kadang memuat tick palsu)
    if daily and len(df):
        df = df[df.index.dayofweek < 5]
    # Buang "spike-and-revert": bar yang melompat jauh lalu langsung kembali (tick palsu, mis. hari libur)
    for _ in range(3):
        r = np.log(df["close"]).diff()
        sd = r.rolling(60, min_periods=20).std().bfill()
        z, zn = r / sd, r.shift(-1) / sd
        bad = (z.abs() > 4) & (zn.abs() > 4) & (np.sign(z) != np.sign(zn)) & ((r + r.shift(-1)).abs() < 0.35 * r.abs())
        if not bad.any():
            break
        df = df[~bad]
    if daily and len(df):
        df = df[~df.index.duplicated(keep="last")]
    return df.sort_index()


def cache_path(data_dir: str, pair: str, timeframe: str) -> Path:
    return Path(data_dir) / "prices" / f"{pair}_{timeframe}.csv"


def get_history(pair: str, cfg: dict, timeframe: str | None = None, max_age_hours: float = 6,
                source=None) -> pd.DataFrame:
    """Ambil data dengan cache. `source` opsional: objek broker dengan get_candles()."""
    timeframe = timeframe or cfg.get("timeframe", "D1")
    path = cache_path(cfg["paths"]["data_dir_abs"], pair, timeframe)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and (time.time() - path.stat().st_mtime) < max_age_hours * 3600:
        df = pd.read_csv(path, index_col=0, parse_dates=True)
        if len(df):
            return df
    try:
        if source is not None and hasattr(source, "get_candles"):
            df = source.get_candles(pair, timeframe, count=5000)
        else:
            df = fetch_yahoo(pair, cfg["research"]["history_years"], timeframe)
        df.to_csv(path)
        return df
    except Exception:
        if path.exists():  # fallback ke cache lama
            return pd.read_csv(path, index_col=0, parse_dates=True)
        raise


def synthetic_ohlc(n: int = 3000, seed: int = 7, start_price: float = 1.10,
                   drift: float = 0.0, vol: float = 0.007, regime_len: int = 250) -> pd.DataFrame:
    """Data sintetis (random walk dengan rezim tren) untuk pengujian/offline."""
    rng = np.random.default_rng(seed)
    trends = np.repeat(rng.normal(0, vol / 4, size=n // regime_len + 1), regime_len)[:n]
    rets = rng.normal(drift, vol, size=n) + trends
    close = start_price * np.exp(np.cumsum(rets))
    open_ = np.concatenate([[start_price], close[:-1]])
    spread = np.abs(rng.normal(0, vol * 0.6, size=n)) * close
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    idx = pd.bdate_range("2010-01-01", periods=n, tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}, index=idx)
