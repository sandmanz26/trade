"""Rapor kinerja nyata & gerbang kelulusan Paper -> Demo -> Live.

Prinsip produk: keputusan untuk memakai uang nyata harus didasarkan pada BUKTI yang terkumpul
(bukan perasaan setelah beberapa trade untung). Gerbang ini bersifat penasihat yang tegas:
UI menampilkan status lulus/belum dan meminta konfirmasi eksplisit bila dilewati.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import numpy as np

STAGES = {"paper": "1. Simulasi (paper)", "demo": "2. Akun demo", "live": "3. Akun live"}
NEXT = {"paper": "demo", "demo": "live", "live": None}


def current_stage(cfg: dict, is_live: bool) -> str:
    if cfg.get("broker", "paper") == "paper":
        return "paper"
    return "live" if is_live else "demo"


def mark_stage(journal, stage: str) -> str:
    key = f"stage_start_{stage}"
    start = journal.get(key)
    if not start:
        first = None
        if stage == "paper":  # tahap paper dimulai sejak catatan ekuitas pertama
            row = journal.query("SELECT MIN(ts) AS t FROM equity")
            first = row[0]["t"] if row else None
        start = first or datetime.now(timezone.utc).isoformat(timespec="seconds")
        journal.set(key, start)
    return start


def _r_multiples(trades: list[dict]) -> list[float]:
    out = []
    for t in trades:
        if t.get("pnl") is not None and (t.get("risk_amount") or 0) > 0:
            out.append(float(t["pnl"]) / float(t["risk_amount"]))
    return out


def scorecard(trades: list[dict], since: str | None = None, broker: str | None = None) -> dict:
    closed = [t for t in trades if t.get("status") == "closed" and t.get("pnl") is not None
              and (since is None or (t.get("exit_time") or "") >= since)
              and (broker is None or t.get("broker") == broker)]
    rs = np.array(_r_multiples(closed))
    pnl = np.array([float(t["pnl"]) for t in closed]) if closed else np.array([])
    sc = {"trades": len(closed), "total_pnl": float(pnl.sum()) if len(pnl) else 0.0}
    if len(rs):
        wins, losses = rs[rs > 0], rs[rs <= 0]
        sc.update(win_rate=float((rs > 0).mean()), avg_r=float(rs.mean()),
                  profit_factor=float(wins.sum() / -losses.sum()) if losses.sum() < 0 else float("inf"),
                  best_r=float(rs.max()), worst_r=float(rs.min()),
                  se_r=float(rs.std(ddof=1) / math.sqrt(len(rs))) if len(rs) > 1 else None)
    per_pair: dict[str, dict] = {}
    for t in closed:
        p = per_pair.setdefault(t["pair"], {"trades": 0, "pnl": 0.0})
        p["trades"] += 1
        p["pnl"] += float(t["pnl"])
    sc["per_pair"] = per_pair
    return sc


def expected_from_research(report: dict | None) -> dict:
    """Ekspektasi (rata-rata OOS walk-forward) dari pair yang boleh ditradingkan."""
    if not report:
        return {}
    rows = [d["oos"] for d in report.get("pairs", {}).values()
            if d.get("status") in ("approved", "watch") and d.get("oos", {}).get("trades")]
    if not rows:
        return {}
    n = sum(r["trades"] for r in rows)
    return {"avg_r": sum(r.get("avg_r", 0) * r["trades"] for r in rows) / n,
            "win_rate": sum(r.get("win_rate", 0) * r["trades"] for r in rows) / n,
            "trades_per_year": n / 10.0}


def uptime(journal, interval_min: int, since: str, days: int = 30) -> float | None:
    start = max(datetime.fromisoformat(since), datetime.now(timezone.utc) - timedelta(days=days))
    hours = (datetime.now(timezone.utc) - start).total_seconds() / 3600
    if hours < 6:
        return None
    n = journal.query("SELECT COUNT(*) AS n FROM equity WHERE ts >= ?", (start.isoformat(timespec="seconds"),))[0]["n"]
    expected = hours * 60 / max(interval_min, 1)
    return min(1.0, n / expected) if expected else None


def gate(cfg: dict, journal, stage: str, report: dict | None, equity: float, min_capital_needed: float | None) -> dict:
    """Kriteria untuk naik ke tahap berikutnya."""
    nxt = NEXT[stage]
    since = mark_stage(journal, stage)
    days = (datetime.now(timezone.utc) - datetime.fromisoformat(since)).days
    sc = scorecard(journal.trades(limit=10_000), since=since)
    exp = expected_from_research(report)
    up = uptime(journal, cfg.get("loop_interval_minutes", 60), since)
    ks_hits = int(journal.get(f"kill_switch_hits_{stage}", 0))
    g = (cfg.get("graduation") or {})
    min_days = g.get("min_days_paper", 90) if stage == "paper" else g.get("min_days_demo", 60)
    min_trades = g.get("min_trades", 10)
    crit = [
        {"kriteria": f"Berjalan minimal {min_days} hari di tahap ini", "nilai": f"{days} hari",
         "ok": days >= min_days},
        {"kriteria": f"Minimal {min_trades} trade selesai (bukti cukup)", "nilai": f"{sc['trades']} trade",
         "ok": sc["trades"] >= min_trades},
        {"kriteria": "Agen aktif ≥ 90% waktu (30 hari terakhir)",
         "nilai": "-" if up is None else f"{up:.0%}", "ok": up is not None and up >= 0.9},
        {"kriteria": "Kill-switch tidak pernah terpicu di tahap ini", "nilai": f"{ks_hits}x", "ok": ks_hits == 0},
    ]
    if exp and sc["trades"] >= 2 and sc.get("se_r"):
        lower = exp["avg_r"] - 2 * sc["se_r"]
        crit.append({"kriteria": "Hasil nyata konsisten dengan riset (rata-rata R ≥ ekspektasi − 2 galat baku)",
                     "nilai": f"{sc['avg_r']:+.2f}R vs ekspektasi {exp['avg_r']:+.2f}R",
                     "ok": sc["avg_r"] >= lower})
    else:
        crit.append({"kriteria": "Hasil nyata konsisten dengan riset", "nilai": "belum cukup trade", "ok": False})
    if min_capital_needed:
        crit.append({"kriteria": "Modal cukup untuk lot minimum pada pair yang ditradingkan",
                     "nilai": f"{equity:,.0f} vs butuh {min_capital_needed:,.0f}", "ok": equity >= min_capital_needed})
    if nxt == "live":
        crit.append({"kriteria": "Broker mengonfirmasi TERTULIS bahwa bot otomatis diizinkan (PADG BI 26/2025)",
                     "nilai": "ya" if (cfg.get("compliance") or {}).get("broker_confirmed_bot") else "belum",
                     "ok": bool((cfg.get("compliance") or {}).get("broker_confirmed_bot"))})
    eta = None
    if exp.get("trades_per_year") and sc["trades"] < min_trades:
        eta = (min_trades - sc["trades"]) / exp["trades_per_year"]
    return {"stage": stage, "next": nxt, "since": since, "days": days, "criteria": crit,
            "eta_years_for_trades": round(eta, 1) if eta else None,
            "passed": all(c["ok"] for c in crit) if nxt else None, "scorecard": sc, "expected": exp}
