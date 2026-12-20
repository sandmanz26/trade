"""Ringkasan "Hari ini" dalam bahasa awam — dipakai di Beranda UI, Telegram, dan CLI.

Tujuan produk: pengguna harus bisa menjawab tiga pertanyaan dalam 10 detik:
  1. Apakah agen sehat dan berjalan?
  2. Apa yang dilakukan agen / mengapa TIDAK trading?
  3. Apakah ada yang perlu saya lakukan sekarang?
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def _ago(iso: str | None) -> tuple[str, float]:
    if not iso:
        return "belum pernah", float("inf")
    dt = datetime.fromisoformat(iso)
    mins = (datetime.now(timezone.utc) - dt).total_seconds() / 60
    if mins < 90:
        return f"{mins:.0f} menit lalu", mins
    if mins < 48 * 60:
        return f"{mins / 60:.0f} jam lalu", mins
    return f"{mins / 1440:.0f} hari lalu", mins


def trigger_text(a: dict) -> str:
    """Kalimat pemicu untuk satu baris analisis (lihat ForexAgent._record_analysis)."""
    if a.get("sinyal") in ("BUY", "SELL"):
        return f"sinyal {a['sinyal']} pada bar terakhir"
    if not a.get("boleh_trade"):
        return "tidak ditradingkan (tidak lolos uji riset)"
    if a.get("arah") == "naik" and a.get("pemicu_buy"):
        return (f"tren naik — BUY bila harga TUTUP di atas {a['pemicu_buy']} "
                f"({a.get('jarak_buy_atr', 0):.1f}× ATR lagi)")
    if a.get("arah") == "turun" and a.get("pemicu_sell"):
        return (f"tren turun — SELL bila harga TUTUP di bawah {a['pemicu_sell']} "
                f"({a.get('jarak_sell_atr', 0):.1f}× ATR lagi)")
    return f"tren belum jelas (skor {a.get('skor_tren', 0):+.2f}) — belum ada setup"


def today(journal, cfg: dict, account: dict | None = None, events: list[dict] | None = None,
          positions: list[dict] | None = None) -> list[tuple[str, str]]:
    """Daftar (level, kalimat). level: ok | info | warn | action."""
    out: list[tuple[str, str]] = []
    interval = cfg.get("loop_interval_minutes", 60)
    hb, mins = _ago(journal.get("heartbeat") or journal.get("last_cycle"))
    if journal.get("paused"):
        out.append(("warn", "Agen sedang DIJEDA — tidak ada sinyal baru yang diproses."))
    elif mins <= 2.5 * interval:
        out.append(("ok", f"Agen aktif. Siklus terakhir {hb}."))
    else:
        out.append(("warn", f"Agen latar belakang tidak berjalan (siklus terakhir {hb}). "
                            "Jalankan `python -m forex_agent run` atau mulai_agen.bat agar sinyal tidak terlewat."))

    rep = journal.latest_research()
    if rep:
        ago, _ = _ago(rep.get("_ts") or rep.get("generated_at"))
        ok = [p for p, d in rep["pairs"].items() if d.get("status") in ("approved", "watch")]
        detail = ", ".join(f"{p} ({'risiko penuh' if rep['pairs'][p]['status'] == 'approved' else 'risiko 50%'})"
                           for p in ok) or "TIDAK ADA — agen tidak akan membuka posisi"
        out.append(("info", f"Riset terakhir {ago}: {len(ok)} dari {len(rep['pairs'])} pair lolos uji → {detail}."))
    else:
        out.append(("action", "Belum ada riset. Klik 'Jalankan riset sekarang' di tab Riset."))

    pend = journal.signals(status="pending")
    for s in pend:
        exp = datetime.fromisoformat(s["ts"]) + timedelta(hours=20)
        left = (exp - datetime.now(timezone.utc)).total_seconds() / 3600
        out.append(("action", f"Sinyal #{s['id']} {s['action']} {s['pair']} menunggu persetujuan Anda "
                              f"(kedaluwarsa ±{max(left, 0):.0f} jam lagi)."))

    if positions:
        upl = sum(p.get("unrealized_pl", 0) for p in positions)
        out.append(("info", f"{len(positions)} posisi terbuka; untung/rugi berjalan {upl:+,.2f} {cfg['account_currency']}."))
    if account:
        dd = account["equity"] / account["peak_equity"] - 1 if account.get("peak_equity") else 0
        if dd <= -cfg["risk"]["max_drawdown"]:
            out.append(("warn", f"KILL-SWITCH aktif: drawdown {dd:.1%}. Agen tidak membuka posisi baru."))
        elif dd <= -cfg["risk"]["drawdown_reduce"]:
            out.append(("warn", f"Drawdown {dd:.1%}: risiko per posisi otomatis dipotong 50%."))

    for a in journal.get("last_analysis") or []:
        if a.get("boleh_trade"):
            out.append(("info", f"{a['pair']}: {trigger_text(a)}."))

    if events:
        traded = {c for p in ((rep or {}).get("pairs") or {}) for c in (p[:3], p[3:])}
        soon = [e for e in events if e.get("impact") == "High" and e.get("currency") in traded
                and datetime.now(timezone.utc) <= e["time"] <= datetime.now(timezone.utc) + timedelta(hours=48)]
        if soon:
            items = "; ".join(f"{e['currency']} {e['title']} ({e['time']:%a %H:%M} UTC)" for e in soon[:4])
            out.append(("info", f"Rilis penting 48 jam ke depan (entry baru diblokir di sekitarnya): {items}."))
    return out


def as_text(items: list[tuple[str, str]]) -> str:
    icon = {"ok": "✅", "info": "•", "warn": "⚠️", "action": "👉"}
    return "\n".join(f"{icon.get(lvl, '•')} {txt}" for lvl, txt in items)
