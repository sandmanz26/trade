"""Manajemen risiko — lapisan terpenting dari sistem.

Prinsip (lihat docs/RESEARCH.md):
  * Fixed-fractional: risiko per posisi kecil (default 0,5% ekuitas).
  * Stop-loss WAJIB untuk setiap posisi, dikirim bersama order ke broker.
  * Batas korelasi: maks N posisi yang searah pada mata uang yang sama (mis. USD).
  * Batas total risiko terbuka, batas rugi harian, dan kill-switch drawdown.
  * Tidak membuka posisi baru menjelang rilis data berdampak tinggi.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from .config import pip_size, split_pair


@dataclass
class Decision:
    approved: bool
    units: float = 0.0
    risk_amount: float = 0.0
    reasons: list[str] = field(default_factory=list)


def convert_rate(src: str, dst: str, price_of: Callable[[str], float | None]) -> float:
    """Kurs 1 unit `src` dalam `dst`, mencoba pasangan langsung, terbalik, lalu lewat USD."""
    src, dst = src.upper(), dst.upper()
    if src == dst:
        return 1.0
    direct = price_of(src + dst)
    if direct:
        return float(direct)
    inverse = price_of(dst + src)
    if inverse:
        return 1.0 / float(inverse)
    if "USD" not in (src, dst):
        return convert_rate(src, "USD", price_of) * convert_rate("USD", dst, price_of)
    raise ValueError(f"Tidak bisa mengonversi {src} ke {dst}")


def quote_to_account_rate(pair: str, account_ccy: str, price_of: Callable[[str], float | None],
                          pair_price: float) -> float:
    """Kurs untuk mengonversi 1 unit mata uang quote ke mata uang akun."""
    base, quote = split_pair(pair)
    acct = account_ccy.upper()
    if quote == acct:
        return 1.0
    if base == acct:
        return 1.0 / pair_price
    return convert_rate(quote, acct, price_of)


def position_units(equity: float, risk_frac: float, entry: float, stop: float, conv: float) -> tuple[float, float]:
    """Jumlah unit mata uang base agar kerugian di stop = risk_frac x ekuitas."""
    dist = abs(entry - stop)
    if dist <= 0 or conv <= 0:
        return 0.0, 0.0
    risk_amount = equity * risk_frac
    units = risk_amount / (dist * conv)
    return units, risk_amount


def currency_exposure(positions: list[dict]) -> dict[str, int]:
    """+1 per posisi yang long mata uang tsb, -1 per posisi short."""
    exp: dict[str, int] = {}
    for p in positions:
        base, quote = split_pair(p["pair"])
        d = 1 if p["side"] == "long" else -1
        exp[base] = exp.get(base, 0) + d
        exp[quote] = exp.get(quote, 0) - d
    return exp


class RiskManager:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.r = cfg["risk"]

    def kill_switch(self, equity: float, peak_equity: float) -> str | None:
        if peak_equity > 0 and equity / peak_equity - 1 <= -self.r["max_drawdown"]:
            return (f"KILL-SWITCH: drawdown {equity / peak_equity - 1:.1%} melewati batas "
                    f"{-self.r['max_drawdown']:.0%}. Agen berhenti membuka posisi baru.")
        return None

    def evaluate(self, signal, account: dict, positions: list[dict], price_of: Callable[[str], float | None],
                 events: list[dict] | None = None, approved_pairs: set[str] | None = None,
                 live_spread_pips: float | None = None, risk_multiplier: float = 1.0) -> Decision:
        """account: {equity, balance, peak_equity, day_start_equity}"""
        d = Decision(False)
        why = d.reasons
        pair = signal.pair
        equity = float(account["equity"])

        ks = self.kill_switch(equity, float(account.get("peak_equity", equity)))
        if ks:
            why.append(ks)
            return d
        dse = float(account.get("day_start_equity", equity))
        if dse > 0 and equity / dse - 1 <= -self.r["daily_loss_limit"]:
            why.append(f"Batas rugi harian tercapai ({equity / dse - 1:.1%}). Tunggu hari berikutnya.")
            return d
        if approved_pairs is not None and pair not in approved_pairs:
            why.append(f"{pair} tidak lolos uji walk-forward riset terakhir — tidak diperdagangkan.")
            return d
        if signal.stop is None or signal.atr is None:
            why.append("Sinyal tanpa stop-loss ditolak.")
            return d
        if any(p["pair"] == pair for p in positions):
            why.append(f"Sudah ada posisi di {pair}.")
            return d
        if len(positions) >= self.r["max_open_positions"]:
            why.append(f"Maks {self.r['max_open_positions']} posisi terbuka sudah tercapai.")
            return d

        side = "long" if signal.action == "BUY" else "short"
        exp = currency_exposure(positions + [{"pair": pair, "side": side}])
        over = [c for c, n in exp.items() if abs(n) > self.r["max_positions_per_currency"]]
        if over:
            why.append(f"Eksposur berlebih pada {', '.join(over)} (posisi berkorelasi). Ditolak.")
            return d

        if live_spread_pips is not None and live_spread_pips > self.r["max_spread_pips"]:
            why.append(f"Spread {live_spread_pips:.1f} pip > batas {self.r['max_spread_pips']} pip. Ditunda.")
            return d

        if events:
            base, quote = split_pair(pair)
            now = datetime.now(timezone.utc)
            horizon = now + timedelta(hours=self.r["news_blackout_hours"])
            for ev in events:
                t = ev.get("time")
                if ev.get("impact", "").lower() == "high" and ev.get("currency") in (base, quote) \
                        and t is not None and now - timedelta(hours=1) <= t <= horizon:
                    why.append(f"Blackout berita: {ev.get('currency')} '{ev.get('title')}' pada "
                               f"{t:%Y-%m-%d %H:%M} UTC.")
                    return d

        conv = quote_to_account_rate(pair, self.cfg["account_currency"], price_of, signal.price)
        risk_frac = self.r["risk_per_trade"] * max(0.0, min(risk_multiplier, 1.5))
        open_risk = sum(float(p.get("risk_amount", 0) or 0) for p in positions) / max(equity, 1e-9)
        room = self.r["max_total_risk"] - open_risk
        if room <= 0:
            why.append(f"Total risiko terbuka {open_risk:.2%} sudah mencapai batas.")
            return d
        if risk_frac > room:
            why.append(f"Risiko dikurangi dari {risk_frac:.2%} ke {room:.2%} (batas total risiko).")
            risk_frac = room
        units, risk_amt = position_units(equity, risk_frac, signal.price, signal.stop, conv)

        # batas leverage
        notional_acct = units * signal.price * conv
        cur_notional = sum(float(p.get("notional", 0) or 0) for p in positions)
        max_notional = self.r["max_leverage"] * equity - cur_notional
        if notional_acct > max_notional:
            if max_notional <= 0:
                why.append("Batas leverage tercapai.")
                return d
            scale = max_notional / notional_acct
            units *= scale
            risk_amt *= scale
            why.append(f"Ukuran dikurangi {1 - scale:.0%} karena batas leverage {self.r['max_leverage']}x.")

        # realisme broker: kelipatan lot & lot minimum (0,01 lot = 1.000 unit)
        step = float(self.r.get("lot_step_units", 1000) or 1)
        min_units = float(self.r.get("min_units", 1000) or 1)
        raw_units = units
        units = float(int(units // step) * step)
        if units < min_units:
            need = min_units / max(raw_units, 1e-9) * equity
            why.append(f"Modal belum cukup untuk {pair}: lot minimum ({min_units:,.0f} unit) akan berisiko "
                       f"{risk_frac * min_units / max(raw_units, 1e-9):.2%} > batas {risk_frac:.2%}. "
                       f"Butuh ekuitas ±{need:,.0f} {self.cfg['account_currency']}.")
            return d
        risk_amt *= units / raw_units
        d.approved, d.units, d.risk_amount = True, units, risk_amt
        stop_pips = abs(signal.price - signal.stop) / pip_size(pair)
        why.append(f"Disetujui: {units:,.0f} unit (~{units / 100_000:.2f} lot), risiko "
                   f"{risk_amt:,.2f} {self.cfg['account_currency']} ({risk_frac:.2%}), stop {stop_pips:.0f} pip.")
        return d
