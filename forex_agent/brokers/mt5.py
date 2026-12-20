"""Adapter MetaTrader 5 (paket resmi `MetaTrader5`).

* Hanya berjalan di Windows, dengan terminal MT5 terpasang & login ke akun broker Anda.
* Jalur paling praktis untuk broker berizin di Indonesia (banyak yang menyediakan MT5).
* Sebelum dipakai, jalankan pemeriksa:  python -m forex_agent cek-mt5
Dokumentasi: https://www.mql5.com/en/docs/python_metatrader5

Catatan desain:
  * P/L posisi tertutup diambil dari RIWAYAT DEAL (profit + swap + komisi + fee), bukan dari
    `position.profit` yang tidak memuat swap & komisi.
  * Akhiran simbol broker (EURUSD.m, EURUSDc, ...) dideteksi otomatis bila tidak diisi.
  * Akun cent (mata uang USC): nilai akun & P/L dibagi 100 sehingga logika risiko tetap dalam USD,
    dan 1 lot setara contract_size/100 unit riil.
"""
from __future__ import annotations

import math
import os
import time

import pandas as pd

from .base import Broker

TF = {"D1": "TIMEFRAME_D1", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "W1": "TIMEFRAME_W1"}
CENT_CURRENCIES = {"USC", "USCENT", "EUC", "EURC", "GBC"}

# Kode retcode order_send yang paling sering dijumpai -> penjelasan + tindakan (Bahasa Indonesia)
RETCODES = {
    10004: "Requote — harga berubah. Coba lagi.",
    10006: "Order ditolak broker.",
    10007: "Order dibatalkan.",
    10013: "Permintaan order tidak valid (cek simbol/volume/harga).",
    10014: "Volume (lot) tidak valid untuk simbol ini — cek lot minimum & kelipatan.",
    10015: "Harga tidak valid.",
    10016: "Stop-loss/take-profit tidak valid — terlalu dekat dengan harga (cek 'stops level' broker).",
    10017: "Trading dinonaktifkan untuk akun/simbol ini.",
    10018: "Pasar sedang tutup.",
    10019: "Margin/dana tidak cukup.",
    10021: "Tidak ada harga untuk memproses order.",
    10024: "Terlalu banyak permintaan — tunggu sebentar.",
    10027: "AutoTrading dimatikan di terminal. Klik tombol 'Algo Trading' di toolbar MT5 hingga hijau.",
    10030: "Mode pengisian (filling) tidak didukung broker.",
    10031: "Tidak ada koneksi ke server broker.",
}
DEAL_REASON = {0: "manual (terminal)", 1: "manual (HP)", 2: "manual (web)", 3: "agen/EA", 4: "stop-loss",
               5: "take-profit", 6: "stop-out (margin habis)", 7: "rollover", 8: "variation margin", 9: "split"}


def explain_retcode(res, mt5) -> str:
    code = getattr(res, "retcode", None)
    msg = RETCODES.get(code, getattr(res, "comment", "") or str(mt5.last_error()))
    return f"[{code}] {msg}"


class MT5Broker(Broker):
    name = "mt5"

    def __init__(self, cfg: dict, mt5_module=None):
        if mt5_module is None:
            try:
                import MetaTrader5 as mt5_module  # type: ignore
            except ImportError as exc:  # pragma: no cover - butuh Windows
                raise RuntimeError("Paket MetaTrader5 tidak terpasang. Di Windows jalankan: pip install MetaTrader5") from exc
        self.mt5 = mt5 = mt5_module
        mc = cfg["mt5"]
        self.cfg = cfg
        self.magic = int(mc.get("magic", 260419))
        self.suffix = mc.get("symbol_suffix", "") or ""
        self._sym_cache: dict[str, str] = {}
        kwargs = {}
        if mc.get("path"):
            kwargs["path"] = mc["path"]
        if mc.get("login"):
            kwargs.update(login=int(mc["login"]), server=mc["server"],
                          password=os.environ.get(mc.get("password_env", "MT5_PASSWORD"), ""))
        if not mt5.initialize(**kwargs):
            raise RuntimeError(f"MT5 initialize gagal: {mt5.last_error()}. Pastikan terminal MT5 terpasang, "
                               "terbuka, dan login/server/password benar.")
        info = mt5.account_info()
        if info is None:
            raise RuntimeError("MT5 tidak mengembalikan info akun — login ke akun broker di terminal MT5 dulu.")
        # trade_mode: 0 = demo, 1 = contest, 2 = real
        self.is_live = bool(info.trade_mode == 2)
        cur = (info.currency or "").upper()
        self.cent = mc.get("account_type", "auto") == "cent" or (mc.get("account_type", "auto") == "auto"
                                                                 and cur in CENT_CURRENCIES)
        self.factor = 100.0 if self.cent else 1.0
        self.currency = {"USC": "USD", "USCENT": "USD", "EUC": "EUR", "EURC": "EUR", "GBC": "GBP"}.get(cur, cur) \
            if self.cent else cur

    # ------------------------------------------------------------ simbol
    def sym(self, pair: str) -> str:
        if pair in self._sym_cache:
            return self._sym_cache[pair]
        m = self.mt5
        candidates = [pair + self.suffix] if self.suffix else [pair]
        if not self.suffix:
            found = m.symbols_get(f"*{pair}*") or []
            names = sorted((s.name for s in found if s.name.upper().startswith(pair)), key=len)
            candidates += [n for n in names if n not in candidates]
        for name in candidates:
            if m.symbol_info(name) is not None:
                m.symbol_select(name, True)
                self._sym_cache[pair] = name
                return name
        raise RuntimeError(f"Simbol {pair} tidak ditemukan di broker. Isi `mt5.symbol_suffix` di config.yaml "
                           "(lihat nama simbol di Market Watch MT5, mis. EURUSD.m) atau keluarkan pair ini dari universe.")

    def _units_per_lot(self, info) -> float:
        return info.trade_contract_size / self.factor

    # ------------------------------------------------------------ akun & harga
    def get_account(self) -> dict:
        a = self.mt5.account_info()
        return {"balance": a.balance / self.factor, "equity": a.equity / self.factor, "currency": self.currency}

    def get_price(self, pair: str) -> dict:
        s = self.sym(pair)
        t = self.mt5.symbol_info_tick(s)
        info = self.mt5.symbol_info(s)
        pip = info.point * (10 if info.digits in (3, 5) else 1)
        return {"bid": t.bid, "ask": t.ask, "mid": (t.bid + t.ask) / 2, "spread_pips": (t.ask - t.bid) / pip}

    def get_candles(self, pair: str, timeframe: str = "D1", count: int = 5000) -> pd.DataFrame:
        tf = getattr(self.mt5, TF.get(timeframe, "TIMEFRAME_D1"))
        rates = self.mt5.copy_rates_from_pos(self.sym(pair), tf, 1, count)  # mulai 1 = bar yang sudah tutup
        if rates is None or len(rates) == 0:
            raise RuntimeError(f"Riwayat harga {pair} kosong dari broker: {self.mt5.last_error()}")
        df = pd.DataFrame(rates)
        df.index = pd.to_datetime(df.pop("time"), unit="s", utc=True)
        return df[["open", "high", "low", "close"]]

    def get_swap_rates(self, pairs: list[str]) -> dict[str, dict]:
        """Swap broker dikonversi ke desimal tahunan (+ = diterima) atas notional.

        swap_mode MT5: 1 = poin/lot/hari, 4 = mata uang deposit/lot/hari,
        5/6 = bunga tahunan (%). Mode lain -> tidak dikonversi (dipakai model).
        """
        m, out = self.mt5, {}
        for pair in pairs:
            try:
                s = self.sym(pair)
                info = m.symbol_info(s)
                tick = m.symbol_info_tick(s)
                if info is None or tick is None:
                    continue
                price = (tick.bid + tick.ask) / 2
                mode = info.swap_mode
                if mode == 1:      # poin per lot per hari
                    conv = lambda v: v * info.point * 365 / price  # noqa: E731
                elif mode == 4 and self.currency == "USD":  # mata uang deposit per lot per hari
                    notional_usd = self._units_per_lot(info) * (price if pair.endswith("USD") else 1.0)
                    conv = lambda v, n=notional_usd: (v / self.factor) * 365 / n  # noqa: E731
                elif mode in (5, 6):  # bunga tahunan %
                    conv = lambda v: v / 100  # noqa: E731
                else:
                    continue
                out[pair] = {"long": conv(info.swap_long), "short": conv(info.swap_short)}
            except Exception:  # noqa: BLE001
                continue
        return out

    # ------------------------------------------------------------ posisi
    def get_positions(self) -> list[dict]:
        out = []
        for p in self.mt5.positions_get() or []:
            if p.magic != self.magic:
                continue  # hanya posisi milik agen ini
            info = self.mt5.symbol_info(p.symbol)
            out.append({"id": str(p.ticket), "pair": p.symbol[:6].upper(), "side": "long" if p.type == 0 else "short",
                        "units": p.volume * self._units_per_lot(info), "lots": p.volume, "entry": p.price_open,
                        "stop": p.sl or None, "tp": p.tp or None,
                        "unrealized_pl": (p.profit + getattr(p, "swap", 0.0)) / self.factor,
                        "open_time": pd.Timestamp(p.time, unit="s", tz="UTC").isoformat()})
        return out

    def closed_position_info(self, position_id) -> dict | None:
        """P/L lengkap posisi yang sudah tertutup dari riwayat deal (profit+swap+komisi+fee)."""
        deals = self.mt5.history_deals_get(position=int(position_id))
        if not deals:
            return None
        outs = [d for d in deals if d.entry in (1, 2, 3)]  # OUT / INOUT / OUT_BY
        if not outs:
            return None  # masih terbuka
        total = sum(d.profit + d.swap + d.commission + getattr(d, "fee", 0.0) for d in deals) / self.factor
        last = max(outs, key=lambda d: d.time)
        return {"id": str(position_id), "exit_price": last.price, "pnl": total,
                "reason": DEAL_REASON.get(last.reason, f"kode {last.reason}"),
                "swap": sum(d.swap for d in deals) / self.factor,
                "commission": sum(d.commission + getattr(d, "fee", 0.0) for d in deals) / self.factor,
                "exit_time": pd.Timestamp(last.time, unit="s", tz="UTC").isoformat()}

    def _filling(self, info) -> int:
        m = self.mt5
        fm = info.filling_mode
        if fm & 1:
            return m.ORDER_FILLING_FOK
        if fm & 2:
            return m.ORDER_FILLING_IOC
        return m.ORDER_FILLING_RETURN

    def _lots(self, info, units: float) -> float:
        lots = units / self._units_per_lot(info)
        step = info.volume_step
        lots = math.floor(lots / step + 1e-9) * step
        return round(min(max(lots, 0.0), info.volume_max), 2)

    def _check_trading_enabled(self) -> None:
        ti = self.mt5.terminal_info()
        if ti is not None and not ti.trade_allowed:
            raise RuntimeError(RETCODES[10027])
        ai = self.mt5.account_info()
        if ai is not None and not getattr(ai, "trade_expert", True):
            raise RuntimeError("Broker tidak mengizinkan trading otomatis (EA) pada akun ini.")

    def place_market_order(self, pair, side, units, stop, tp=None, comment=""):
        m = self.mt5
        self._check_trading_enabled()
        s = self.sym(pair)
        info = m.symbol_info(s)
        lots = self._lots(info, units)
        if lots < info.volume_min:
            raise RuntimeError(f"Ukuran {lots} lot < minimum broker {info.volume_min} lot. Modal belum cukup "
                               "untuk risiko yang ditetapkan (lihat Kalkulator modal).")
        tick = m.symbol_info_tick(s)
        req = {"action": m.TRADE_ACTION_DEAL, "symbol": s, "volume": lots,
               "type": m.ORDER_TYPE_BUY if side == "long" else m.ORDER_TYPE_SELL,
               "price": tick.ask if side == "long" else tick.bid,
               "sl": round(stop, info.digits), "deviation": 20, "magic": self.magic,
               "comment": comment[:31], "type_time": m.ORDER_TIME_GTC, "type_filling": self._filling(info)}
        if tp:
            req["tp"] = round(tp, info.digits)
        check = m.order_check(req) if hasattr(m, "order_check") else None
        if check is not None and getattr(check, "retcode", 0) not in (0, m.TRADE_RETCODE_DONE):
            raise RuntimeError(f"Pemeriksaan order gagal: {explain_retcode(check, m)}")
        res = m.order_send(req)
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            raise RuntimeError(f"Order gagal: {explain_retcode(res, m)}")
        # ID posisi = tiket posisi dengan identifier = tiket order pembuka (umumnya sama, tidak dijamin)
        pos_id = res.order
        for _ in range(5):
            match = [p for p in (m.positions_get(symbol=s) or []) if getattr(p, "identifier", p.ticket) == res.order]
            if match:
                pos_id = match[0].ticket
                break
            time.sleep(0.2)
        return {"id": str(pos_id), "fill_price": res.price, "lots": lots}

    def modify_stop(self, position_id, stop):
        m = self.mt5
        pos = m.positions_get(ticket=int(position_id))
        if not pos:
            return
        p = pos[0]
        info = m.symbol_info(p.symbol)
        res = m.order_send({"action": m.TRADE_ACTION_SLTP, "position": p.ticket, "symbol": p.symbol,
                            "sl": round(stop, info.digits), "tp": p.tp, "magic": self.magic})
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            raise RuntimeError(f"Ubah stop-loss gagal: {explain_retcode(res, m)}")

    def close_position(self, position_id):
        m = self.mt5
        self._check_trading_enabled()
        pos = m.positions_get(ticket=int(position_id))
        if not pos:
            info = self.closed_position_info(position_id)
            if info:
                return info
            raise RuntimeError(f"Posisi {position_id} tidak ditemukan.")
        p = pos[0]
        info = m.symbol_info(p.symbol)
        tick = m.symbol_info_tick(p.symbol)
        req = {"action": m.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume, "position": p.ticket,
               "type": m.ORDER_TYPE_SELL if p.type == 0 else m.ORDER_TYPE_BUY,
               "price": tick.bid if p.type == 0 else tick.ask, "deviation": 20, "magic": self.magic,
               "comment": "forex-agent close", "type_time": m.ORDER_TIME_GTC, "type_filling": self._filling(info)}
        res = m.order_send(req)
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            raise RuntimeError(f"Tutup posisi gagal: {explain_retcode(res, m)}")
        for _ in range(5):
            done = self.closed_position_info(p.ticket)
            if done:
                return done
            time.sleep(0.3)
        return {"exit_price": res.price, "pnl": (p.profit + getattr(p, "swap", 0.0)) / self.factor,
                "reason": "agen/EA"}


# ---------------------------------------------------------------- pemeriksa koneksi

def diagnose(cfg: dict, mt5_module=None) -> list[tuple[str, str]]:
    """Pemeriksaan penyiapan MT5 langkah demi langkah. Return [(status, pesan)], status: ok|warn|fail."""
    out: list[tuple[str, str]] = []
    if mt5_module is None:
        try:
            import MetaTrader5 as mt5_module  # type: ignore
        except ImportError:
            import platform
            out.append(("fail", "Paket MetaTrader5 belum terpasang"
                        + ("" if platform.system() == "Windows" else " — paket ini HANYA tersedia untuk Windows")
                        + ". Jalankan: pip install MetaTrader5"))
            return out
    out.append(("ok", "Paket MetaTrader5 terpasang."))
    try:
        b = MT5Broker(cfg, mt5_module)
    except Exception as exc:  # noqa: BLE001
        out.append(("fail", str(exc)))
        return out
    m = b.mt5
    ti, ai = m.terminal_info(), m.account_info()
    out.append(("ok", f"Terhubung ke terminal (build {getattr(ti, 'build', '?')})."))
    if ti is not None and not ti.connected:
        out.append(("fail", "Terminal tidak terhubung ke server broker — cek internet/login."))
    if ti is not None and not ti.trade_allowed:
        out.append(("fail", RETCODES[10027]))
    else:
        out.append(("ok", "Algo Trading aktif di terminal."))
    kind = {0: "DEMO", 1: "KONTES", 2: "LIVE (UANG NYATA)"}.get(ai.trade_mode, "?")
    out.append(("warn" if ai.trade_mode == 2 else "ok",
                f"Akun {ai.login} @ {ai.server} ({getattr(ai, 'company', '')}) — {kind}, mata uang {ai.currency}, "
                f"leverage 1:{ai.leverage}, saldo {ai.balance:,.2f}."))
    if not getattr(ai, "trade_expert", True):
        out.append(("fail", "Broker menonaktifkan trading otomatis (EA) untuk akun ini."))
    if b.cent:
        out.append(("warn", "Akun CENT terdeteksi: nilai akun dikonversi ke USD (÷100). Catatan kepatuhan: PADG BI "
                            "26/2025 Pasal 9 menetapkan ukuran kontrak 100.000 unit — akun cent umumnya hanya ada di "
                            "broker offshore yang tidak berizin BI."))
    if b.currency != cfg.get("account_currency", "USD").upper():
        out.append(("fail", f"Mata uang akun broker ({b.currency}) berbeda dengan `account_currency` di config "
                            f"({cfg.get('account_currency')}). Samakan agar perhitungan risiko benar."))
    for pair in cfg["universe"]:
        try:
            s = b.sym(pair)
            info, px = m.symbol_info(s), b.get_price(pair)
            notes = []
            if getattr(info, "trade_mode", 4) == 0:
                notes.append("trading DINONAKTIFKAN untuk simbol ini")
            min_units = info.volume_min * b._units_per_lot(info)
            if min_units > cfg["risk"].get("min_units", 1000) + 1e-9:
                notes.append(f"lot minimum broker {info.volume_min} (= {min_units:,.0f} unit) lebih besar dari "
                             f"`risk.min_units` — samakan di config")
            if px["spread_pips"] > cfg["risk"]["max_spread_pips"]:
                notes.append(f"spread saat ini {px['spread_pips']:.1f} pip > batas {cfg['risk']['max_spread_pips']}")
            out.append(("warn" if notes else "ok",
                        f"{pair} → simbol '{s}': lot min {info.volume_min}, step {info.volume_step}, kontrak "
                        f"{info.trade_contract_size:,.0f}, spread {px['spread_pips']:.1f} pip"
                        + (f" — {'; '.join(notes)}" if notes else "")))
        except Exception as exc:  # noqa: BLE001
            out.append(("fail", f"{pair}: {exc}"))
    if b.suffix == "" and any(b._sym_cache.get(p, p) != p for p in cfg["universe"]):
        suf = {b._sym_cache[p][6:] for p in b._sym_cache if b._sym_cache[p] != p}
        out.append(("warn", f"Akhiran simbol terdeteksi otomatis: {', '.join(sorted(suf))}. Sebaiknya tulis di "
                            "`mt5.symbol_suffix` agar pasti."))
    return out
