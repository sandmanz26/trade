"""Modul RISET — mengumpulkan bukti sebelum agen boleh trading.

Yang dilakukan setiap siklus riset (default: tiap 7 hari):
  1. Data harga historis tiap pair (Yahoo / broker).
  2. Validasi walk-forward strategi per pair (latih -> uji out-of-sample -> geser).
     Pair dikelompokkan: approved (risiko penuh), watch (risiko 50%), rejected (tidak ditradingkan).
  3. Suku bunga bank sentral (BIS) -> selisih carry/swap tiap pair.
  4. Posisi spekulan CFTC COT (leveraged funds) -> tanda "crowding" (persentil 3 tahun).
  5. Kalender ekonomi minggu ini (rilis berdampak tinggi -> blackout).
  6. Headline berita & rilis bank sentral (RSS) -> sentimen leksikon hawkish/dovish.
  7. (Opsional) Ringkasan riset oleh Claude AI — hanya PENASIHAT: boleh mengurangi risiko/memveto,
     tidak pernah menambah risiko atau membuat order sendiri.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .backtest import walk_forward
from .config import split_pair
from .data import get_history
from .strategy import compute_features

UA = {"User-Agent": "Mozilla/5.0 (forex-agent research client)"}
BIS_AREA = {"USD": "US", "EUR": "XM", "GBP": "GB", "JPY": "JP", "AUD": "AU", "CHF": "CH", "CAD": "CA", "NZD": "NZ",
            "NOK": "NO", "SEK": "SE"}
COT_CODE = {"EUR": "099741", "GBP": "096742", "JPY": "097741", "AUD": "232741",
            "CHF": "092741", "CAD": "090741", "NZD": "112741"}
CB_RSS = {
    "USD": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    "EUR": "https://www.ecb.europa.eu/rss/press.html",
    "GBP": "https://www.bankofengland.co.uk/rss/news",
    "JPY": "https://www.boj.or.jp/en/rss/whatsnew.xml",
    "AUD": "https://www.rba.gov.au/rss/rss-cb-media-releases.xml",
    "CAD": "https://www.bankofcanada.ca/content_type/press-releases/feed/",
    "NZD": "https://www.rbnz.govt.nz/feeds/news",
    "CHF": "https://www.snb.ch/public/rss/en/pressrel",
}
NEWS_RSS = ["https://www.investing.com/rss/news_1.rss"]
CCY_WORDS = {
    "USD": ["dollar", "fed ", "fomc", "powell", "u.s.", "us "], "EUR": ["euro", "ecb", "lagarde", "eurozone"],
    "GBP": ["sterling", "pound", "boe", "bank of england", "uk "], "JPY": ["yen", "boj", "bank of japan", "japan"],
    "AUD": ["aussie", "australian", "rba"], "CAD": ["loonie", "canadian", "bank of canada", "boc"],
    "CHF": ["franc", "snb", "swiss"], "NZD": ["kiwi", "rbnz", "new zealand"],
}
HAWKISH = ["hike", "raise", "raised", "increase", "tighten", "hawkish", "inflation persistent", "higher rates",
           "rally", "strengthen", "surge", "gains", "jumps", "beats"]
DOVISH = ["cut", "lower", "ease", "easing", "dovish", "slowdown", "recession", "weaken", "slump", "falls",
          "drops", "tumbles", "misses", "maintained"]


# ---------------------------------------------------------------- utilitas cache

def _cached_json(cfg: dict, name: str, max_age_h: float, fetch):
    path = Path(cfg["paths"]["data_dir_abs"]) / "research_cache" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and time.time() - path.stat().st_mtime < max_age_h * 3600:
        return json.loads(path.read_text())
    try:
        val = fetch()
        path.write_text(json.dumps(val, default=str))
        return val
    except Exception as exc:  # noqa: BLE001
        if path.exists():
            return json.loads(path.read_text())
        return {"_error": str(exc)}


# ---------------------------------------------------------------- suku bunga (carry)

def fetch_policy_rates(cfg: dict) -> dict:
    """Suku bunga kebijakan terbaru per mata uang (BIS WS_CBPOL, tanpa API key)."""
    def fetch():
        areas = "+".join(BIS_AREA.values())
        url = f"https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/D.{areas}?lastNObservations=1&format=csv"
        r = requests.get(url, headers=UA, timeout=30)
        r.raise_for_status()
        inv = {v: k for k, v in BIS_AREA.items()}
        out = {}
        for row in csv.DictReader(io.StringIO(r.text)):
            ccy = inv.get(row["REF_AREA"])
            if ccy and row.get("OBS_VALUE"):
                out[ccy] = {"rate": float(row["OBS_VALUE"]), "date": row["TIME_PERIOD"]}
        return out
    return _cached_json(cfg, "policy_rates", 12, fetch)


def fetch_rate_history(cfg: dict, start: str = "2005-01") -> pd.DataFrame:
    """Riwayat bulanan suku bunga kebijakan (untuk memodelkan swap di backtest)."""
    def fetch():
        areas = "+".join(BIS_AREA.values())
        url = (f"https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/M.{areas}"
               f"?startPeriod={start}&format=csv")
        r = requests.get(url, headers=UA, timeout=60)
        r.raise_for_status()
        inv = {v: k for k, v in BIS_AREA.items()}
        rows = [{"ccy": inv[x["REF_AREA"]], "date": x["TIME_PERIOD"], "rate": float(x["OBS_VALUE"])}
                for x in csv.DictReader(io.StringIO(r.text)) if x.get("OBS_VALUE") and x["REF_AREA"] in inv]
        return rows
    rows = _cached_json(cfg, "rate_history", 72, fetch)
    if not isinstance(rows, list) or not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"]).dt.tz_localize("UTC") + pd.offsets.MonthEnd(0)
    return df.pivot_table(index="date", columns="ccy", values="rate").sort_index()


def carry_series(pair: str, hist: pd.DataFrame) -> pd.Series | float:
    """Selisih suku bunga tahunan (desimal) untuk posisi LONG: rate(base) - rate(quote).
    Markup swap broker diterapkan terpisah di backtest (costs.swap_markup_annual)."""
    base, quote = split_pair(pair)
    if hist.empty or base not in hist or quote not in hist:
        return 0.0
    return ((hist[base] - hist[quote]) / 100.0).ffill()


# ---------------------------------------------------------------- COT

def fetch_cot(cfg: dict) -> dict:
    """Net posisi leveraged funds (TFF) + persentil 156 minggu per mata uang."""
    def fetch():
        out = {}
        for ccy, code in COT_CODE.items():
            params = {"$where": f"cftc_contract_market_code='{code}'",
                      "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": "170",
                      "$select": "report_date_as_yyyy_mm_dd,lev_money_positions_long,lev_money_positions_short"}
            r = requests.get("https://publicreporting.cftc.gov/resource/gpe5-46if.json", params=params,
                             headers=UA, timeout=30)
            r.raise_for_status()
            rows = r.json()
            seen, nets = set(), []
            for x in rows:
                d = x["report_date_as_yyyy_mm_dd"][:10]
                if d in seen:
                    continue
                seen.add(d)
                nets.append((d, float(x["lev_money_positions_long"]) - float(x["lev_money_positions_short"])))
            if not nets:
                continue
            nets.sort()
            vals = np.array([n for _, n in nets[-156:]])
            pct = float((vals < vals[-1]).mean())
            out[ccy] = {"date": nets[-1][0], "net": nets[-1][1], "pct_3y": round(pct, 2)}
            time.sleep(0.3)
        return out
    return _cached_json(cfg, "cot", 24, fetch)


# ---------------------------------------------------------------- kalender ekonomi

def fetch_calendar(cfg: dict) -> list[dict]:
    def fetch():
        r = requests.get("https://nfs.faireconomy.media/ff_calendar_thisweek.json", headers=UA, timeout=30)
        r.raise_for_status()
        if "json" not in r.headers.get("content-type", "") and not r.text.lstrip().startswith("["):
            raise RuntimeError("Kalender: respons bukan JSON (kemungkinan rate-limit)")
        return r.json()
    raw = _cached_json(cfg, "calendar", 2, fetch)
    if not isinstance(raw, list):
        return []
    events = []
    for e in raw:
        try:
            t = datetime.fromisoformat(e["date"]).astimezone(timezone.utc)
        except Exception:  # noqa: BLE001
            continue
        events.append({"time": t, "currency": e.get("country"), "title": e.get("title"),
                       "impact": e.get("impact"), "forecast": e.get("forecast"), "previous": e.get("previous")})
    return events


# ---------------------------------------------------------------- berita & sentimen

def _parse_rss(text: str) -> list[dict]:
    items = []
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError:
        return items
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        title = date = ""
        for ch in it:
            t = ch.tag.split("}")[-1]
            if t == "title":
                title = (ch.text or "").strip()
            elif t in ("pubDate", "updated", "published", "date"):
                date = (ch.text or "").strip()
        if title:
            items.append({"title": title, "date": date})
    return items


def fetch_news(cfg: dict) -> list[dict]:
    def fetch():
        out = []
        for ccy, url in CB_RSS.items():
            try:
                r = requests.get(url, headers=UA, timeout=20)
                if r.ok:
                    out += [{"source": f"bank sentral {ccy}", "ccy_hint": ccy, **x} for x in _parse_rss(r.text)[:8]]
            except Exception:  # noqa: BLE001
                pass
        for url in NEWS_RSS:
            try:
                r = requests.get(url, headers=UA, timeout=20)
                if r.ok:
                    out += [{"source": "investing.com", "ccy_hint": None, **x} for x in _parse_rss(r.text)[:40]]
            except Exception:  # noqa: BLE001
                pass
        return out
    res = _cached_json(cfg, "news", 1, fetch)
    return res if isinstance(res, list) else []


def lexicon_sentiment(news: list[dict]) -> dict[str, float]:
    """Skor sederhana -1..+1 per mata uang (positif = cenderung menguat/hawkish)."""
    score: dict[str, list[int]] = {c: [] for c in CCY_WORDS}
    for n in news:
        t = " " + n["title"].lower() + " "
        targets = [n["ccy_hint"]] if n.get("ccy_hint") else [c for c, ws in CCY_WORDS.items() if any(w in t for w in ws)]
        h = sum(w in t for w in HAWKISH)
        d = sum(w in t for w in DOVISH)
        if h == d:
            continue
        for c in targets:
            if c in score:
                score[c].append(1 if h > d else -1)
    return {c: round(float(np.mean(v)), 2) if v else 0.0 for c, v in score.items()}


# ---------------------------------------------------------------- ringkasan AI (opsional)

AI_SCHEMA = {
    "type": "object",
    "properties": {
        "summary_id": {"type": "string", "description": "Ringkasan kondisi pasar dalam Bahasa Indonesia (maks 200 kata)"},
        "pairs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "pair": {"type": "string"},
                    "fundamental_bias": {"type": "number", "description": "-1 (bearish pair) .. +1 (bullish pair)"},
                    "risk_flag": {"type": "boolean", "description": "true bila ada risiko event/crowding yg signifikan"},
                    "note_id": {"type": "string"},
                },
                "required": ["pair", "fundamental_bias", "risk_flag", "note_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary_id", "pairs"],
    "additionalProperties": False,
}


def ai_brief(cfg: dict, context: dict) -> dict | None:
    """Minta Claude menyusun ringkasan riset terstruktur. Butuh kredensial Anthropic."""
    if not cfg["research"].get("use_ai_brief"):
        return None
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
            or os.environ.get("ANTHROPIC_PROFILE") or Path.home().joinpath(".config/anthropic").exists()):
        return None
    try:
        import anthropic
    except ImportError:
        return None
    system = (
        "Anda analis riset FX senior. Tugas Anda: menilai konteks fundamental (suku bunga, posisi COT, "
        "kalender ekonomi, headline) untuk tiap pair. Bersikap skeptis dan konservatif; jangan mengarang "
        "data yang tidak ada di input. Output Anda HANYA penasihat: dipakai untuk MENGURANGI risiko atau "
        "menunda entry, tidak pernah untuk menambah risiko. Tulis catatan dalam Bahasa Indonesia yang ringkas."
    )
    client = anthropic.Anthropic()
    try:
        resp = client.beta.messages.create(
            model=cfg["research"].get("ai_model", "claude-opus-5-5"),
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=system,
            output_config={"effort": "medium",
                           "format": {"type": "json_schema", "schema": AI_SCHEMA}},
            messages=[{"role": "user", "content": "Data riset terbaru (JSON):\n" + json.dumps(context, default=str)}],
        )
    except anthropic.APIConnectionError as exc:
        return {"_error": f"Koneksi ke Claude API gagal: {exc}"}
    except anthropic.APIStatusError as exc:
        return {"_error": f"Claude API error {exc.status_code}: {exc.message}"}
    if resp.stop_reason == "refusal":
        return {"_error": "Permintaan ditolak oleh model (refusal)."}
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"_error": "Respons AI bukan JSON valid", "raw": text[:500]}


# ---------------------------------------------------------------- orkestrasi

def classify(m: dict, rcfg: dict) -> str:
    """approved: bukti cukup (PF & SQN) -> risiko penuh; watch: ekspektasi OOS positif tapi lemah -> 50%;
    rejected: ekspektasi OOS <= 0 atau sampel terlalu kecil."""
    pf = m.get("profit_factor", 0.0) or 0.0
    if m.get("trades", 0) < rcfg["min_oos_trades"] or m.get("avg_r", 0) <= 0:
        return "rejected"
    if pf >= rcfg["min_oos_profit_factor"] and m.get("sqn", 0) >= rcfg.get("min_oos_sqn", 1.0):
        return "approved"
    if pf >= rcfg.get("watch_oos_profit_factor", 1.0):
        return "watch"
    return "rejected"


def run_research(cfg: dict, source=None, progress=None) -> dict:
    rcfg = cfg["research"]
    say = progress or (lambda msg: None)
    report: dict = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pairs": {},
                    "notes": []}

    rates = fetch_policy_rates(cfg) if rcfg.get("use_rates") else {}
    rate_hist = fetch_rate_history(cfg) if rcfg.get("use_rates") else pd.DataFrame()
    cot = fetch_cot(cfg) if rcfg.get("use_cot") else {}
    events = fetch_calendar(cfg) if rcfg.get("use_calendar") else []
    news = fetch_news(cfg) if rcfg.get("use_news") else []
    senti = lexicon_sentiment(news) if news else {}
    report.update(rates=rates, cot=cot, sentiment=senti,
                  events=[{**e, "time": e["time"].isoformat()} for e in events if e["impact"] == "High"],
                  headlines=[n["title"] for n in news[:25]])

    oos_rets = {}
    for pair in cfg["universe"]:
        say(f"Riset {pair}: data & walk-forward...")
        try:
            df = get_history(pair, cfg, source=source)
        except Exception as exc:  # noqa: BLE001
            report["pairs"][pair] = {"status": "rejected", "error": str(exc)}
            continue
        carry = carry_series(pair, rate_hist)
        wf = walk_forward(pair, df, cfg, carry_annual_long=carry)
        status = classify(wf["oos_metrics"], rcfg)
        f = compute_features(df, cfg["strategy"], wf["final_params"]).iloc[-1]
        base, quote = split_pair(pair)
        carry_now = None
        if base in rates and quote in rates and "rate" in rates[base]:
            carry_now = round(rates[base]["rate"] - rates[quote]["rate"], 3)
        crowd = []
        for ccy, sign in ((base, 1), (quote, -1)):
            c = cot.get(ccy) if isinstance(cot, dict) else None
            if c and isinstance(c, dict) and "pct_3y" in c:
                if c["pct_3y"] >= 0.9:
                    crowd.append(f"spekulan sangat net-long {ccy} (persentil {c['pct_3y']:.0%})")
                elif c["pct_3y"] <= 0.1:
                    crowd.append(f"spekulan sangat net-short {ccy} (persentil {c['pct_3y']:.0%})")
        report["pairs"][pair] = {
            "status": status,
            "params": wf["final_params"],
            "oos": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in wf["oos_metrics"].items()},
            "baseline": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in wf["baseline_metrics"].items()},
            "n_trials": wf["n_trials"],
            "windows": wf["windows"],
            "snapshot": {"price": round(float(f["close"]), 5), "trend_score": float(f["trend_score"]),
                         "adx": round(float(f["adx"]), 1), "atr": float(f["atr"]),
                         "vol_ratio": round(float(f["vol_ratio"]), 2),
                         "bar_time": str(df.index[-1])},
            "carry_long_pct": carry_now,
            "sentiment": round(senti.get(base, 0) - senti.get(quote, 0), 2) if senti else 0.0,
            "crowding": crowd,
        }
        if status != "rejected":
            oos_rets[pair] = wf["oos_equity"].pct_change().fillna(0)

    if oos_rets:
        port = pd.DataFrame(oos_rets).fillna(0).sum(axis=1)
        eq = (1 + port).cumprod()
        yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
        report["portfolio_oos"] = {
            "pairs": list(oos_rets), "total_return": round(float(eq.iloc[-1] - 1), 4),
            "cagr": round(float(eq.iloc[-1] ** (1 / yrs) - 1), 4),
            "max_drawdown": round(float((eq / eq.cummax() - 1).min()), 4),
            "sharpe": round(float(port.mean() / port.std() * np.sqrt(260)) if port.std() > 0 else 0.0, 2),
        }
        report["portfolio_equity"] = {str(k.date()): round(float(v), 5) for k, v in eq.iloc[::5].items()}
    else:
        report["portfolio_oos"] = None
        report["notes"].append("Tidak ada pair yang lolos validasi out-of-sample. Agen TIDAK akan membuka posisi "
                               "baru — ini perilaku yang disengaja (tidak ada bukti edge = tidak trading).")

    ctx = {k: report[k] for k in ("rates", "cot", "sentiment", "events", "headlines")}
    ctx["pairs"] = {p: {k: v for k, v in d.items() if k in ("status", "snapshot", "carry_long_pct", "crowding", "oos")}
                    for p, d in report["pairs"].items()}
    say("Menyusun ringkasan AI (opsional)...")
    brief = ai_brief(cfg, ctx)
    if brief:
        report["ai_brief"] = brief
    return report


def approved_pairs(report: dict | None) -> dict[str, dict]:
    """{pair: {"status","params","risk_mult"}} untuk pair yang boleh ditradingkan."""
    if not report:
        return {}
    out = {}
    ai = {p["pair"]: p for p in (report.get("ai_brief") or {}).get("pairs", [])} if isinstance(report.get("ai_brief"), dict) else {}
    for pair, d in report.get("pairs", {}).items():
        if d.get("status") not in ("approved", "watch"):
            continue
        mult = 1.0 if d["status"] == "approved" else 0.5
        if d.get("crowding"):
            mult *= 0.75
        out[pair] = {"status": d["status"], "params": d["params"], "risk_mult": mult,
                     "carry_long_pct": d.get("carry_long_pct"), "ai": ai.get(pair)}
    return out


def research_is_stale(report: dict | None, cfg: dict) -> bool:
    if not report:
        return True
    ts = datetime.fromisoformat(report["generated_at"])
    return datetime.now(timezone.utc) - ts > timedelta(days=cfg["research"]["refresh_days"])
