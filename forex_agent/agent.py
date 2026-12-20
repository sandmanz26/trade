"""Orkestrator agen trading.

Satu SIKLUS:
  1. Sinkronisasi posisi & ekuitas (cek stop pada broker simulasi).
  2. Riset ulang bila laporan terakhir sudah basi (default 7 hari).
  3. Kelola posisi terbuka: trailing stop (hanya mengetat) & sinyal keluar.
  4. Cari sinyal baru pada pair yang lolos riset -> filter -> manajemen risiko.
  5. Mode 'auto': eksekusi langsung. Mode 'approval': masuk antrean persetujuan di UI.
Agen bertindak pada bar HARIAN yang sudah tutup; sinyal yang sama tidak diproses dua kali.
"""
from __future__ import annotations

import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

import pandas as pd

from .brokers import make_broker
from .config import load_config
from .data import get_history
from .journal import Journal, now_iso
from .notify import HELP, Notifier, poll_forever
from .research import approved_pairs, fetch_calendar, research_is_stale, run_research
from .risk import RiskManager, quote_to_account_rate
from .strategy import Signal, compute_features, latest_signal, trailing_stop


def closed_bars(df: pd.DataFrame, timeframe: str = "D1") -> pd.DataFrame:
    """Buang bar harian yang belum selesai (hari berjalan, UTC)."""
    if timeframe != "D1" or df.empty:
        return df
    today = pd.Timestamp.now(tz="UTC").normalize()
    idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
    return df[idx.normalize() < today]


class ForexAgent:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or load_config()
        self.j = Journal(self.cfg["paths"]["db_abs"])
        self.risk = RiskManager(self.cfg)
        self.notifier = Notifier(self.cfg, self.j)
        self._broker = None
        self._lock = threading.RLock()  # cycle/execute dari UI, Telegram, dan loop tidak boleh tumpang tindih

    @property
    def broker(self):
        if self._broker is None:
            self._broker = make_broker(self.cfg, self.j)
        return self._broker

    def _data_source(self):
        """Broker nyata (MT5/OANDA) juga menjadi sumber data harga; paper memakai Yahoo."""
        return None if self.cfg.get("broker", "paper") == "paper" else self.broker

    def log(self, msg: str, level: str = "INFO") -> None:
        self.j.log(msg, level)
        print(f"[{datetime.now():%H:%M:%S}] {level}: {msg}", flush=True)

    # ------------------------------------------------------------ status akun
    def account_state(self) -> dict:
        acct = self.broker.get_account()
        eq = float(acct["equity"])
        peak = max(float(self.j.get("peak_equity", eq)), eq)
        self.j.set("peak_equity", peak)
        today = datetime.now(timezone.utc).date().isoformat()
        if self.j.get("day") != today:
            self.j.set("day", today)
            self.j.set("day_start_equity", eq)
        dse = float(self.j.get("day_start_equity", eq))
        self.j.record_equity(eq, float(acct["balance"]))
        return {**acct, "peak_equity": peak, "day_start_equity": dse, "drawdown": eq / peak - 1 if peak else 0}

    def research(self, force: bool = False) -> dict:
        rep = self.j.latest_research()
        if force or research_is_stale(rep, self.cfg):
            self.log("Memulai riset (walk-forward, suku bunga, COT, kalender, berita)...")
            rep = run_research(self.cfg, source=self._data_source(), progress=lambda m: self.log(m))
            self.j.save_research(rep)
            ok = [p for p, d in rep["pairs"].items() if d.get("status") in ("approved", "watch")]
            self.log(f"Riset selesai. Pair yang boleh ditradingkan: {', '.join(ok) or 'TIDAK ADA'}")
        return rep

    # ------------------------------------------------------------ sinkronisasi
    def _sync_closed(self, closed_events: list[dict]) -> None:
        open_trades = self.j.trades(status="open")
        live_ids = {p["id"] for p in self.broker.get_positions()}
        by_id = {c["id"]: c for c in closed_events}
        for t in open_trades:
            if t["broker"] != self.broker.name:
                continue
            if t["broker_id"] in live_ids:
                continue
            ev = by_id.get(t["broker_id"])
            if ev is None and hasattr(self.broker, "closed_position_info"):
                try:  # broker nyata: ambil P/L lengkap (termasuk swap & komisi) dari riwayat deal
                    ev = self.broker.closed_position_info(t["broker_id"])
                except Exception as exc:  # noqa: BLE001
                    self.log(f"Riwayat deal {t['pair']} belum bisa dibaca: {exc}", "WARN")
                    continue  # coba lagi di siklus berikutnya
                if ev is None:
                    continue  # broker belum mencatat penutupan; jangan tandai tertutup dulu
            ev = ev or {}
            self.j.update_trade(t["id"], status="closed", exit_time=ev.get("exit_time") or now_iso(),
                                exit=ev.get("exit_price"), pnl=ev.get("pnl"),
                                note=ev.get("reason", "ditutup di broker (stop/TP/manual)"))
            pnl = ev.get("pnl")
            msg = (f"Posisi {t['pair']} {t['side']} tertutup ({ev.get('reason', 'di broker')})"
                   + (f", P/L {pnl:,.2f} {self.cfg['account_currency']}" if pnl is not None else ""))
            self.log(msg)
            self.notifier.send(("🟢 " if (pnl or 0) > 0 else "🔴 ") + msg, "trade")

    # ------------------------------------------------------------ siklus utama
    def cycle(self) -> dict:
        with self._lock:
            summary = self._cycle()
        self._daily_brief()
        return summary

    def _daily_brief(self) -> None:
        """Ringkasan harian ke Telegram, sekali per hari (setelah 00:00 UTC = 07:00 WIB)."""
        today = datetime.now(timezone.utc).date().isoformat()
        if not self.notifier.enabled or self.j.get("daily_brief_sent") == today:
            return
        try:
            from .brief import as_text, today as brief_today
            acct = self.broker.get_account()
            acct["peak_equity"] = float(self.j.get("peak_equity", acct["equity"]))
            events = fetch_calendar(self.cfg) if self.cfg["research"].get("use_calendar") else []
            txt = as_text(brief_today(self.j, self.cfg, acct, events, self.broker.get_positions()))
            if self.notifier.send(f"📋 Ringkasan harian Forex Agent\nEkuitas {acct['equity']:,.2f} {acct['currency']}\n{txt}",
                                  "daily"):
                self.j.set("daily_brief_sent", today)
        except Exception as exc:  # noqa: BLE001
            self.log(f"Ringkasan harian gagal: {exc}", "WARN")

    def _cycle(self) -> dict:
        summary = {"time": now_iso(), "actions": []}
        if self.j.get("paused", False):
            self.log("Agen dalam status JEDA — siklus dilewati.")
            return summary
        self.j.set("last_cycle", now_iso())
        closed = self.broker.update()
        self._sync_closed(closed)
        acct = self.account_state()
        summary["account"] = acct

        rep = self.research()
        self.update_carry_tracker()
        tradeable = approved_pairs(rep)
        events = fetch_calendar(self.cfg) if self.cfg["research"].get("use_calendar") else []
        positions = self.broker.get_positions()
        open_trades = {t["broker_id"]: t for t in self.j.trades(status="open") if t["broker"] == self.broker.name}

        # 3) kelola posisi terbuka
        for p in positions:
            if p["id"] not in open_trades:
                continue  # bukan milik agen
            t = open_trades[p["id"]]
            params = (tradeable.get(p["pair"]) or {}).get("params") or eval_params(t, self.cfg)
            try:
                df = closed_bars(get_history(p["pair"], self.cfg, source=self._data_source()))
                sig = latest_signal(p["pair"], df, self.cfg["strategy"], params, position_side=p["side"])
                if sig.action in ("EXIT_LONG", "EXIT_SHORT"):
                    res = self.broker.close_position(p["id"])
                    self.j.update_trade(t["id"], status="closed", exit_time=now_iso(), exit=res.get("exit_price"),
                                        pnl=res.get("pnl"), note="; ".join(sig.reasons))
                    self.log(f"TUTUP {p['pair']} {p['side']}: {sig.reasons[-1]} | P/L {res.get('pnl', 0):,.2f}")
                    self.notifier.send(f"{'🟢' if (res.get('pnl') or 0) > 0 else '🔴'} Posisi {p['pair']} "
                                       f"{p['side']} ditutup: {sig.reasons[-1]}. P/L {res.get('pnl', 0):,.2f} "
                                       f"{self.cfg['account_currency']}", "trade")
                    summary["actions"].append(f"close {p['pair']}")
                    continue
                new_stop = trailing_stop(df, p["side"], t["entry_time"], p["stop"] or t["stop"],
                                         self.cfg["strategy"], params)
                cur = p["stop"] or t["stop"]
                if (p["side"] == "long" and new_stop > cur * 1.00001) or (p["side"] == "short" and new_stop < cur * 0.99999):
                    self.broker.modify_stop(p["id"], new_stop)
                    self.j.update_trade(t["id"], stop=new_stop)
                    self.log(f"Trailing stop {p['pair']}: {cur:.5f} -> {new_stop:.5f}")
            except Exception as exc:  # noqa: BLE001
                self.log(f"Gagal mengelola posisi {p['pair']}: {exc}", "ERROR")

        # 4) sinyal baru
        ks = self.risk.kill_switch(acct["equity"], acct["peak_equity"])
        if ks:
            self.log(ks, "WARN")
            day = datetime.now(timezone.utc).date().isoformat()
            if self.j.get("kill_switch_day") != day:
                from .readiness import current_stage
                stage = current_stage(self.cfg, self.broker.is_live)
                self.j.set(f"kill_switch_hits_{stage}", int(self.j.get(f"kill_switch_hits_{stage}", 0)) + 1)
                self.j.set("kill_switch_day", day)
            self.notifier.send("⛔ " + ks + " Tinjau hasil & riset sebelum melanjutkan.", "risk",
                               dedupe_key=f"ks-{day}")
            summary["actions"].append("kill-switch")
            return summary
        dd_mult = 0.5 if acct["drawdown"] <= -self.cfg["risk"]["drawdown_reduce"] else 1.0
        if dd_mult < 1:
            self.log(f"Drawdown {acct['drawdown']:.1%} — risiko per posisi dipotong 50%.", "WARN")

        now = datetime.now(timezone.utc)
        positions = self.broker.get_positions()
        pos_view = [{"pair": p["pair"], "side": p["side"],
                     "risk_amount": (open_trades.get(p["id"]) or {}).get("risk_amount", 0) if p.get("stop") and
                     ((p["side"] == "long" and p["stop"] < p["entry"]) or (p["side"] == "short" and p["stop"] > p["entry"])) else 0,
                     "notional": (open_trades.get(p["id"]) or {}).get("notional", 0)} for p in positions]
        pending_pairs = {s["pair"] for s in self.j.signals(status="pending")}
        self._record_analysis(rep, tradeable)
        for pair, info in tradeable.items():
            if any(p["pair"] == pair for p in positions) or pair in pending_pairs:
                continue
            try:
                df = closed_bars(get_history(pair, self.cfg, source=self._data_source()))
            except Exception as exc:  # noqa: BLE001
                self.log(f"Data {pair} gagal: {exc}", "ERROR")
                continue
            bar_key = f"last_bar_{pair}"
            if self.j.get(bar_key) == str(df.index[-1]):
                continue  # bar ini sudah diproses
            self.j.set(bar_key, str(df.index[-1]))
            sig = latest_signal(pair, df, self.cfg["strategy"], info["params"])
            if sig.action not in ("BUY", "SELL"):
                continue
            mult = info["risk_mult"] * dd_mult * sig.size_mult
            blocked = self._extra_filters(sig, info, now)
            ai = info.get("ai") or {}
            if ai:
                bias = float(ai.get("fundamental_bias", 0))
                against = (sig.action == "BUY" and bias <= -0.5) or (sig.action == "SELL" and bias >= 0.5)
                if against and ai.get("risk_flag"):
                    blocked.append(f"Veto AI: bias fundamental berlawanan & ada risiko ({ai.get('note_id', '')}).")
                elif against or ai.get("risk_flag"):
                    mult *= 0.5
                    sig.reasons.append(f"AI: risiko dipotong 50% — {ai.get('note_id', '')}")
            if blocked:
                self.j.add_signal(sig.to_dict(), "blocked", blocked)
                self.log(f"Sinyal {sig.action} {pair} DIBLOKIR: {blocked[0]}")
                continue
            try:
                px = self.broker.get_price(pair)
                spread = px.get("spread_pips")
            except Exception:  # noqa: BLE001
                spread = None
            dec = self.risk.evaluate(sig, acct, pos_view, self.broker.mid_price, events=events,
                                     approved_pairs=set(tradeable), live_spread_pips=spread, risk_multiplier=mult)
            if not dec.approved:
                self.j.add_signal(sig.to_dict(), "blocked", dec.reasons)
                self.log(f"Sinyal {sig.action} {pair} ditolak manajemen risiko: {dec.reasons[-1]}")
                continue
            if self.cfg["mode"] == "auto":
                sid = self.j.add_signal(sig.to_dict(), "approved", dec.reasons, dec.units, dec.risk_amount)
                self.execute(sid)
                summary["actions"].append(f"{sig.action} {pair}")
                positions = self.broker.get_positions()
                pos_view.append({"pair": pair, "side": "long" if sig.action == "BUY" else "short",
                                 "risk_amount": dec.risk_amount, "notional": 0})
            else:
                sid = self.j.add_signal(sig.to_dict(), "pending", dec.reasons, dec.units, dec.risk_amount)
                self.log(f"Sinyal {sig.action} {pair} menunggu persetujuan Anda ({dec.units:,.0f} unit).")
                self.notifier.send(self._signal_text(sid), "signal",
                                   buttons=[[("✅ Setujui", f"ok:{sid}"), ("❌ Tolak", f"no:{sid}")]])
                summary["actions"].append(f"pending {sig.action} {pair}")
        self._expire_pending()
        return summary

    def update_carry_tracker(self) -> None:
        """Perbarui portofolio bayangan carry. Kegagalannya tidak pernah menghentikan trading."""
        if not (self.cfg.get("carry_tracker") or {}).get("enabled", True):
            return
        from .carry_tracker import CarryTracker
        try:
            src = None if self.cfg.get("broker", "paper") == "paper" else self.broker
            st = CarryTracker(self.cfg, self.j, src).update()
            if st:
                self.j.set("carry_track_last_ok", now_iso())
        except Exception as exc:  # noqa: BLE001
            self.log(f"Pelacak carry gagal diperbarui: {exc}", "WARN")

    def _record_analysis(self, rep: dict, tradeable: dict) -> None:
        """Simpan analisis terbaru semua pair (untuk ditampilkan di UI: mengapa trade / tidak)."""
        out = []
        for pair in self.cfg["universe"]:
            d = (rep or {}).get("pairs", {}).get(pair, {})
            params = d.get("params") or self.cfg["strategy"]["default_params"]
            try:
                df = closed_bars(get_history(pair, self.cfg, source=self._data_source()))
                sig = latest_signal(pair, df, self.cfg["strategy"], params)
                f = compute_features(df, self.cfg["strategy"], params).iloc[-1]
                th = self.cfg["strategy"]["min_trend_score"]
                atr = float(f["atr"]) if f["atr"] == f["atr"] else None
                # level pemicu untuk bar BERIKUTNYA: channel N bar terakhir termasuk bar ini
                hi = float(df["high"].tail(int(params["entry_lookback"])).max())
                lo = float(df["low"].tail(int(params["entry_lookback"])).min())
                out.append({"pair": pair, "status_riset": d.get("status", "-"), "sinyal": sig.action,
                            "harga": round(sig.price, 5), "skor_tren": sig.trend_score,
                            "arah": "naik" if sig.trend_score >= th else "turun" if sig.trend_score <= -th else "datar",
                            "pemicu_buy": round(hi, 5), "pemicu_sell": round(lo, 5),
                            "jarak_buy_atr": round((hi - sig.price) / atr, 2) if atr else None,
                            "jarak_sell_atr": round((sig.price - lo) / atr, 2) if atr else None,
                            "bar": sig.bar_time[:10], "alasan": " | ".join(sig.reasons),
                            "boleh_trade": pair in tradeable})
            except Exception as exc:  # noqa: BLE001
                out.append({"pair": pair, "status_riset": d.get("status", "-"), "sinyal": "ERROR", "alasan": str(exc)})
        self.j.set("last_analysis", out)

    def _extra_filters(self, sig: Signal, info: dict, now: datetime) -> list[str]:
        r = self.cfg["risk"]
        out = []
        if now.weekday() == 4 and now.hour >= r.get("no_friday_entry_after_utc", 18):
            out.append("Jumat malam (UTC) — hindari risiko gap akhir pekan.")
        if now.weekday() >= 5:
            out.append("Pasar tutup (akhir pekan).")
        carry = info.get("carry_long_pct")
        if carry is not None:
            pay = -carry / 100 if sig.action == "BUY" else carry / 100  # >0 berarti membayar swap
            if pay > r.get("max_adverse_carry", 0.02) and abs(sig.trend_score) < 1:
                out.append(f"Swap merugikan ~{pay:.1%}/thn dan tren belum penuh (skor {sig.trend_score:+.2f}).")
        return out

    def _expire_pending(self, hours: int = 20) -> None:
        for s in self.j.signals(status="pending"):
            if datetime.fromisoformat(s["ts"]) < datetime.now(timezone.utc) - timedelta(hours=hours):
                self.j.set_signal_status(s["id"], "expired")

    # ------------------------------------------------------------ eksekusi
    def execute(self, signal_id: int) -> dict:
        with self._lock:
            return self._execute(signal_id)

    def _signal_text(self, sid: int) -> str:
        import json
        s = self.j.query("SELECT * FROM signals WHERE id=?", (sid,))[0]
        why = json.loads(s["reasons"])
        return (f"🔔 Sinyal #{sid}: {s['action']} {s['pair']} @ {s['price']:.5f}\n"
                f"Stop {s['stop']:.5f} · {s['units']:,.0f} unit (~{s['units'] / 100_000:.2f} lot) · "
                f"risiko {s['risk_amount']:,.2f} {self.cfg['account_currency']}\n"
                + "\n".join(f"• {r}" for r in why[:4])
                + f"\nBroker: {self.cfg['broker']}. Kedaluwarsa ±20 jam.")

    def _execute(self, signal_id: int) -> dict:
        rows = self.j.query("SELECT * FROM signals WHERE id=?", (signal_id,))
        if not rows:
            return {"ok": False, "reason": "sinyal tidak ditemukan"}
        s = rows[0]
        if s["status"] not in ("pending", "approved"):
            return {"ok": False, "reason": f"status sinyal sudah '{s['status']}'"}
        side = "long" if s["action"] == "BUY" else "short"
        px = self.broker.get_price(s["pair"])
        cur = px["ask"] if side == "long" else px["bid"]
        # validasi ulang: harga tidak boleh sudah melewati stop / terlalu jauh dari harga sinyal
        stop_dist = abs(s["price"] - s["stop"])
        if (side == "long" and cur <= s["stop"]) or (side == "short" and cur >= s["stop"]) \
                or abs(cur - s["price"]) > 0.5 * stop_dist:
            self.j.set_signal_status(signal_id, "stale")
            self.log(f"Sinyal #{signal_id} {s['pair']} kedaluwarsa: harga sudah bergerak jauh ({cur:.5f}).", "WARN")
            return {"ok": False, "reason": "harga sudah bergerak terlalu jauh dari harga sinyal — dibatalkan demi keamanan"}
        try:
            res = self.broker.place_market_order(s["pair"], side, s["units"], s["stop"],
                                                 comment=f"forex-agent #{signal_id}")
        except Exception as exc:  # noqa: BLE001
            self.j.set_signal_status(signal_id, "error")
            self.log(f"Order {s['pair']} gagal: {exc}", "ERROR")
            self.notifier.send(f"❗ Order {s['pair']} gagal: {exc}", "error")
            return {"ok": False, "reason": str(exc)}
        conv = quote_to_account_rate(s["pair"], self.cfg["account_currency"], self.broker.mid_price, res["fill_price"])
        self.j.open_trade(broker=self.broker.name, broker_id=str(res["id"]), pair=s["pair"], side=side,
                          units=s["units"], entry_time=now_iso(), entry=res["fill_price"], stop=s["stop"],
                          status="open", risk_amount=s["risk_amount"],
                          notional=s["units"] * res["fill_price"] * conv, params=s["params"])
        self.j.set_signal_status(signal_id, "executed")
        self.log(f"EKSEKUSI {s['action']} {s['pair']} {s['units']:,.0f} unit @ {res['fill_price']:.5f}, "
                 f"stop {s['stop']:.5f} [{self.broker.name}{' LIVE' if self.broker.is_live else ''}]")
        self.notifier.send(f"✅ Tereksekusi: {s['action']} {s['pair']} {s['units']:,.0f} unit @ {res['fill_price']:.5f}, "
                           f"stop {s['stop']:.5f} [{self.broker.name}{' LIVE' if self.broker.is_live else ''}]", "trade")
        return {"ok": True, **res}

    def reject(self, signal_id: int) -> None:
        rows = self.j.query("SELECT status FROM signals WHERE id=?", (signal_id,))
        if not rows or rows[0]["status"] != "pending":
            return
        self.j.set_signal_status(signal_id, "rejected")
        self.log(f"Sinyal #{signal_id} ditolak oleh pengguna.")

    def close_all(self) -> None:
        own = {t["broker_id"]: t for t in self.j.trades(status="open") if t["broker"] == self.broker.name}
        for p in self.broker.get_positions():
            if p["id"] in own:
                res = self.broker.close_position(p["id"])
                self.j.update_trade(own[p["id"]]["id"], status="closed", exit_time=now_iso(),
                                    exit=res.get("exit_price"), pnl=res.get("pnl"), note="ditutup manual (close-all)")
        self.log("Semua posisi agen ditutup.", "WARN")

    # ------------------------------------------------------------ Telegram
    def handle_telegram(self, kind: str, value: str) -> str | None:
        if kind == "callback" and ":" in value:
            act, sid = value.split(":", 1)
            if not sid.isdigit():
                return None
            if act == "ok":
                res = self.execute(int(sid))
                return f"Sinyal #{sid}: " + ("dieksekusi ✅" if res.get("ok") else f"tidak dieksekusi — {res.get('reason')}")
            if act == "no":
                self.reject(int(sid))
                return f"Sinyal #{sid} ditolak."
            return None
        cmd = value.split()[0].lower().split("@")[0] if value else ""
        if cmd in ("/start", "/bantuan", "/help"):
            return HELP
        if cmd == "/jeda":
            self.j.set("paused", True)
            return "⏸️ Agen dijeda. Ketik /lanjut untuk melanjutkan."
        if cmd == "/lanjut":
            self.j.set("paused", False)
            return "▶️ Agen dilanjutkan."
        if cmd == "/sinyal":
            pend = self.j.signals(status="pending")
            if not pend:
                return "Tidak ada sinyal yang menunggu persetujuan."
            for s in pend:
                self.notifier.send(self._signal_text(s["id"]), "info",
                                   buttons=[[("✅ Setujui", f"ok:{s['id']}"), ("❌ Tolak", f"no:{s['id']}")]])
            return None
        if cmd in ("/status", "/hari_ini"):
            from .brief import as_text, today as brief_today
            acct = self.broker.get_account()
            acct["peak_equity"] = float(self.j.get("peak_equity", acct["equity"]))
            pos = self.broker.get_positions()
            head = f"Ekuitas {acct['equity']:,.2f} {acct['currency']} · {len(pos)} posisi terbuka\n"
            return head + as_text(brief_today(self.j, self.cfg, acct, None, pos))
        return "Perintah tidak dikenal. " + HELP

    # ------------------------------------------------------------ loop
    def run_forever(self) -> None:
        if self.broker.is_live and self.cfg.get("mode") == "auto" and not self.cfg.get("i_understand_live_risk"):
            raise SystemExit("Akun LIVE + mode auto memerlukan `i_understand_live_risk: true` di config.yaml.")
        self.log(f"Agen berjalan: broker={self.broker.name}, mode={self.cfg['mode']}, "
                 f"interval={self.cfg['loop_interval_minutes']} menit, telegram={'aktif' if self.notifier.enabled else 'mati'}")
        stop = threading.Event()
        if self.notifier.enabled:
            threading.Thread(target=poll_forever, args=(self.notifier, self.handle_telegram, stop),
                             daemon=True).start()
            self.notifier.send(f"🚀 Forex Agent mulai berjalan (broker {self.broker.name}, mode {self.cfg['mode']}). "
                               "Ketik /bantuan untuk perintah.", "info")
        fails = 0
        try:
            while True:
                try:
                    self.j.set("heartbeat", now_iso())
                    self.cycle()
                    fails = 0
                except Exception as exc:  # noqa: BLE001
                    fails += 1
                    self.log(f"Siklus gagal: {exc}\n{traceback.format_exc()}", "ERROR")
                    if fails in (1, 3, 10):
                        self.notifier.send(f"❗ Siklus agen gagal ({fails}x berturut-turut): {exc}", "error")
                # heartbeat tetap diperbarui selama menunggu agar UI tahu proses masih hidup
                end = time.time() + self.cfg["loop_interval_minutes"] * 60
                while time.time() < end:
                    time.sleep(min(60, max(1, end - time.time())))
                    self.j.set("heartbeat", now_iso())
        finally:
            stop.set()


def eval_params(trade: dict, cfg: dict) -> dict:
    import json
    try:
        p = json.loads(trade.get("params") or "{}")
        return p or cfg["strategy"]["default_params"]
    except Exception:  # noqa: BLE001
        return cfg["strategy"]["default_params"]
