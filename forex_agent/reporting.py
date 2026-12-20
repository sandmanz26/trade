"""Laporan dalam Rupiah & ekspor untuk pelaporan pajak (SPT).

Catatan (docs/RESEARCH.md §2): keuntungan derivatif dilaporkan di SPT tahunan dengan tarif
progresif PPh Pasal 17; bukan PPh final. Ekspor ini membantu pencatatan — bukan nasihat pajak.
"""
from __future__ import annotations

import pandas as pd

from .data import get_history


def usdidr_history(cfg: dict) -> pd.Series:
    return get_history("USDIDR", cfg, max_age_hours=12)["close"]


def usdidr_now(cfg: dict) -> float | None:
    try:
        return float(usdidr_history(cfg).iloc[-1])
    except Exception:  # noqa: BLE001
        return None


def to_idr(amount: float, cfg: dict, rate: float | None = None) -> float | None:
    acct = cfg.get("account_currency", "USD").upper()
    if acct == "IDR":
        return amount
    if acct != "USD":
        return None
    rate = rate or usdidr_now(cfg)
    return amount * rate if rate else None


def tax_export(trades: list[dict], cfg: dict) -> pd.DataFrame:
    """Trade selesai + kurs USD/IDR penutupan hari exit (Yahoo) + P/L dalam Rupiah."""
    closed = [t for t in trades if t.get("status") == "closed" and t.get("pnl") is not None]
    if not closed:
        return pd.DataFrame()
    df = pd.DataFrame(closed)[["id", "broker", "pair", "side", "units", "entry_time", "entry", "exit_time",
                               "exit", "pnl"]].copy()
    df["exit_date"] = pd.to_datetime(df["exit_time"], utc=True).dt.normalize()
    acct = cfg.get("account_currency", "USD").upper()
    if acct == "USD":
        try:
            rates = usdidr_history(cfg)
            df["kurs_usdidr"] = [float(rates[rates.index <= d].iloc[-1]) if (rates.index <= d).any() else None
                                 for d in df["exit_date"]]
        except Exception:  # noqa: BLE001
            df["kurs_usdidr"] = None
        df["pnl_idr"] = df["pnl"] * df["kurs_usdidr"]
    elif acct == "IDR":
        df["kurs_usdidr"] = None
        df["pnl_idr"] = df["pnl"]
    df["tahun"] = df["exit_date"].dt.year
    df = df.rename(columns={"pnl": f"pnl_{acct.lower()}"}).drop(columns=["exit_date"])
    return df.sort_values("exit_time")


def yearly_summary(export: pd.DataFrame) -> pd.DataFrame:
    if export.empty:
        return export
    cols = [c for c in export.columns if c.startswith("pnl_")]
    g = export.groupby("tahun")
    out = g[cols].sum()
    out["jumlah_trade"] = g.size()
    return out.reset_index()
