"""Kalkulator kecukupan modal.

Fakta produk: lot terkecil di broker ritel = 0,01 lot = 1.000 unit. Dengan stop berbasis ATR
(biasanya 120-270 pip di bar harian) dan risiko 0,5%, modal minimum per pair adalah
sekitar USD 2.500-5.000. Di bawah itu agen TIDAK BISA mematuhi aturan risikonya sendiri,
sehingga sinyal akan ditolak — bukan dipaksakan dengan risiko lebih besar.
"""
from __future__ import annotations

from .config import pip_size
from .risk import quote_to_account_rate


def min_capital(pair: str, price: float, stop_distance: float, risk_frac: float, min_units: float,
                price_of, account_ccy: str = "USD") -> float:
    """Ekuitas minimum agar 1 lot minimum (min_units) berisiko tepat `risk_frac`."""
    conv = quote_to_account_rate(pair, account_ccy, price_of, price)
    return min_units * stop_distance * conv / risk_frac


def capital_table(report: dict | None, cfg: dict, price_of, equity: float | None = None) -> list[dict]:
    """Modal minimum per pair dari snapshot riset terakhir (harga, ATR, parameter stop)."""
    if not report:
        return []
    rf = cfg["risk"]["risk_per_trade"]
    min_units = cfg["risk"].get("min_units", 1000)
    rows = []
    for pair, d in report.get("pairs", {}).items():
        sn, params = d.get("snapshot"), d.get("params")
        if not sn or not params:
            continue
        dist = params["stop_atr"] * sn["atr"]
        mult = 0.5 if d.get("status") == "watch" else 1.0  # rejected: tampilkan "seandainya lolos" (risiko penuh)
        try:
            need = min_capital(pair, sn["price"], dist, rf * mult, min_units, price_of, cfg["account_currency"])
        except ValueError:
            continue
        rows.append({"pair": pair, "status": d.get("status"), "stop_pip": round(dist / pip_size(pair)),
                     "risiko_efektif": rf * mult, "modal_minimum": round(need, 0),
                     "cukup": (equity >= need) if equity is not None else None})
    return rows
