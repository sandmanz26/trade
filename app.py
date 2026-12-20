"""Antarmuka web sederhana untuk Forex Agent.

Jalankan:  streamlit run app.py
Agen latar belakang (opsional, untuk berjalan 24/7):  python -m forex_agent run
"""
from __future__ import annotations

import json

import altair as alt
import pandas as pd
import streamlit as st

from forex_agent.agent import ForexAgent
from forex_agent.backtest import run_backtest, walk_forward
from forex_agent.brief import today as brief_today
from forex_agent.brief import trigger_text
from forex_agent.capital import capital_table
from forex_agent.config import RISK_PROFILES, apply_profile, load_config, save_config
from forex_agent.data import get_history
from forex_agent.journal import reset_paper_account
from forex_agent.notify import Notifier
from forex_agent.readiness import STAGES, current_stage, gate
from forex_agent.reporting import tax_export, usdidr_now, yearly_summary
from forex_agent.research import carry_series, fetch_calendar, fetch_rate_history

SERIES_1 = "#257de0"     # warna seri tunggal (biru)
CRITICAL = "#ec4647"     # drawdown

st.set_page_config(page_title="Forex Agent", page_icon="💱", layout="wide")


@st.cache_resource
def get_agent() -> ForexAgent:
    return ForexAgent(load_config())


def line_chart(df: pd.DataFrame, x: str, y: str, title: str, color: str = SERIES_1, fmt: str = ",.2f"):
    """Satu seri, garis 2px, tooltip saat hover, grid samar."""
    hover = alt.selection_point(fields=[x], nearest=True, on="pointerover", empty=False)
    base = alt.Chart(df).encode(x=alt.X(f"{x}:T", title=None))
    axis_fmt = ",.0f" if df[y].abs().max() >= 100 else ".3f"
    line = base.mark_line(strokeWidth=2, color=color).encode(
        y=alt.Y(f"{y}:Q", title=title, scale=alt.Scale(zero=False), axis=alt.Axis(format=axis_fmt)))
    pts = base.mark_point(size=60, filled=True, color=color).encode(
        y=f"{y}:Q", opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip(f"{x}:T", title="Tanggal"), alt.Tooltip(f"{y}:Q", title=title, format=fmt)],
    ).add_params(hover)
    rule = base.mark_rule(color="#9c9c9c", strokeWidth=1).encode(
        opacity=alt.condition(hover, alt.value(0.6), alt.value(0))).transform_filter(hover)
    chart = (line + pts + rule).properties(height=260).configure_axis(gridColor="#e6e6e6", gridOpacity=0.6,
                                                                       domain=False, labelColor="#666666",
                                                                       titleColor="#666666")
    st.altair_chart(chart, width="stretch")
    with st.expander("Lihat sebagai tabel"):
        st.dataframe(df, width="stretch", hide_index=True)


agent = get_agent()
cfg = agent.cfg
j = agent.j

st.title("💱 Forex Agent — riset dulu, baru trading")
live = False
broker_ok = True
try:
    live = agent.broker.is_live
except Exception as exc:  # noqa: BLE001
    broker_ok = False
    st.error(f"Broker '{cfg['broker']}' belum bisa dihubungkan: {exc}. Periksa tab Pengaturan.")
stage = current_stage(cfg, live)
mode_txt = "OTOMATIS" if cfg["mode"] == "auto" else "PERSETUJUAN MANUAL"
banner = (f"Tahap **{STAGES[stage]}** · Broker **{cfg['broker'].upper()}**"
          f"{' — 🔴 UANG NYATA' if live else ''} · Mode **{mode_txt}** · Profil risiko **{cfg.get('risk_profile', 'kustom')}**")
(st.error if live else st.info)(banner)
st.caption("⚠️ Trading forex berleverage berisiko tinggi; 74–89% akun ritel CFD merugi (ESMA). "
           "Tidak ada sistem yang menjamin profit. Sistem ini sengaja TIDAK trading bila tidak ada bukti.")


@st.cache_data(ttl=3600, show_spinner=False)
def _usdidr() -> float | None:
    return usdidr_now(cfg)


def idr(amount: float) -> str:
    if cfg.get("account_currency", "USD").upper() == "IDR":
        return ""
    rate = _usdidr()
    return f"≈ Rp{amount * rate / 1e6:,.1f} jt" if rate and cfg.get("account_currency", "USD").upper() == "USD" else ""


def account_snapshot():
    acct = agent.broker.get_account()
    acct["peak_equity"] = max(float(j.get("peak_equity", acct["equity"])), acct["equity"])
    return acct, agent.broker.get_positions()


tab_home, tab_sig, tab_res, tab_rapor, tab_carry, tab_bt, tab_log, tab_set = st.tabs(
    ["🏠 Beranda", "🔔 Sinyal", "🔬 Riset", "🎓 Rapor & Kesiapan", "📈 Carry (prospektif)", "🧪 Backtest",
     "📒 Log", "⚙️ Pengaturan"])

# ---------------------------------------------------------------- BERANDA
with tab_home:
    rep_home = j.latest_research()
    if not rep_home:
        st.subheader("👋 Mulai di sini")
        st.markdown(
            "1. **Jalankan riset** — agen menguji strategi di 15 tahun data dan memilih pair yang punya bukti.\n"
            "2. **Biarkan berjalan di simulasi (paper)** dengan *persetujuan manual*. Aktifkan notifikasi Telegram "
            "di Pengaturan agar sinyal tidak terlewat.\n"
            "3. **Pantau tab Rapor & Kesiapan** — pindah ke akun demo/live hanya bila semua kriteria terpenuhi.")
        if st.button("🔬 Jalankan riset pertama (±1–2 menit)", type="primary"):
            with st.spinner("Mengunduh data & menguji strategi..."):
                agent.research(force=True)
            st.rerun()

    c1, c2, c3 = st.columns(3)
    if c1.button("▶️ Jalankan 1 siklus sekarang", width="stretch"):
        with st.spinner("Agen bekerja (riset bila perlu, cek sinyal, kelola posisi)..."):
            res = agent.cycle()
        st.success(f"Selesai. Aksi: {', '.join(res.get('actions', [])) or 'tidak ada'}")
    paused = j.get("paused", False)
    if c2.button("▶️ Lanjutkan agen" if paused else "⏸️ Jeda agen", width="stretch"):
        j.set("paused", not paused)
        st.rerun()
    if c3.button("⛔ Tutup semua posisi agen", width="stretch"):
        st.session_state["confirm_close"] = True
    if st.session_state.get("confirm_close"):
        st.warning("Yakin menutup SEMUA posisi milik agen?")
        a, b = st.columns(2)
        if a.button("Ya, tutup semua"):
            agent.close_all()
            st.session_state["confirm_close"] = False
            st.rerun()
        if b.button("Batal"):
            st.session_state["confirm_close"] = False
            st.rerun()

    acct, pos = (None, [])
    if broker_ok:
        try:
            acct, pos = account_snapshot()
        except Exception as exc:  # noqa: BLE001
            st.warning(f"Tidak dapat membaca akun: {exc}")
    if acct:
        m = st.columns(4)
        m[0].metric("Ekuitas", f"{acct['equity']:,.2f} {acct['currency']}")
        if idr(acct["equity"]):
            m[0].caption(idr(acct["equity"]))
        m[1].metric("Drawdown dari puncak", f"{acct['equity'] / acct['peak_equity'] - 1:.2%}",
                    help=f"Risiko dipotong di −{cfg['risk']['drawdown_reduce']:.0%}, kill-switch di −{cfg['risk']['max_drawdown']:.0%}")
        m[2].metric("Posisi terbuka", len(pos))
        m[3].metric("Menunggu persetujuan", len(j.signals(status="pending")))

    st.subheader("Hari ini")
    events_home = []
    try:
        events_home = fetch_calendar(cfg) if cfg["research"].get("use_calendar") else []
    except Exception:  # noqa: BLE001
        pass
    for lvl, txt in brief_today(j, cfg, acct, events_home, pos):
        {"ok": st.success, "warn": st.warning, "action": st.warning}.get(lvl, st.info)(txt)

    if acct and rep_home:
        caps = [r for r in capital_table(rep_home, cfg, agent.broker.mid_price, acct["equity"])
                if r["status"] in ("approved", "watch")]
        short = [r for r in caps if not r["cukup"]]
        if short:
            st.error("💰 Modal belum cukup untuk lot minimum pada: " + ", ".join(
                f"{r['pair']} (butuh ±{r['modal_minimum']:,.0f} {cfg['account_currency']} {idr(r['modal_minimum'])})"
                for r in short) + ". Agen akan menolak sinyal di pair ini alih-alih menaikkan risiko. "
                "Lihat kalkulator modal di Pengaturan.")

    if pos:
        st.subheader("Posisi terbuka")
        st.dataframe(pd.DataFrame(pos)[["pair", "side", "units", "entry", "stop", "unrealized_pl", "open_time"]],
                     width="stretch", hide_index=True)

    an = j.get("last_analysis")
    if an:
        with st.expander("Analisis per pair (siklus terakhir)"):
            df_an = pd.DataFrame(an)
            df_an["yang ditunggu agen"] = [trigger_text(a) for a in an]
            st.dataframe(df_an[[c for c in ["pair", "status_riset", "sinyal", "harga", "skor_tren",
                                            "yang ditunggu agen", "bar"] if c in df_an]],
                         width="stretch", hide_index=True)

    eq = pd.DataFrame(j.equity_curve())
    if len(eq) > 1:
        eq["ts"] = pd.to_datetime(eq["ts"])
        st.subheader("Kurva ekuitas")
        line_chart(eq[["ts", "equity"]], "ts", "equity", "Ekuitas")

# ---------------------------------------------------------------- SINYAL
with tab_sig:
    st.subheader("Menunggu persetujuan Anda")
    pend = j.signals(status="pending")
    if not pend:
        st.write("Tidak ada sinyal tertunda.")
    for s in pend:
        with st.container(border=True):
            st.markdown(f"**#{s['id']} {s['action']} {s['pair']}** @ {s['price']:.5f} · stop {s['stop']:.5f} · "
                        f"{s['units']:,.0f} unit · risiko {s['risk_amount']:,.2f} {cfg['account_currency']} · "
                        f"keyakinan {s['confidence']:.2f}")
            for r in json.loads(s["reasons"]) + json.loads(s["decision"]):
                st.markdown(f"- {r}")
            a, b = st.columns(2)
            if a.button("✅ Setujui & eksekusi", key=f"ok{s['id']}"):
                st.write(agent.execute(s["id"]))
                st.rerun()
            if b.button("❌ Tolak", key=f"no{s['id']}"):
                agent.reject(s["id"])
                st.rerun()
    st.subheader("Riwayat sinyal")
    hist = j.signals(limit=200)
    if hist:
        df = pd.DataFrame(hist)
        df["alasan"] = df["decision"].apply(lambda x: "; ".join(json.loads(x))[:200])
        st.dataframe(df[["id", "ts", "pair", "action", "price", "stop", "units", "status", "alasan"]],
                     width="stretch", hide_index=True)

# ---------------------------------------------------------------- RISET
with tab_res:
    rep = j.latest_research()
    if st.button("🔬 Jalankan riset sekarang (±1–2 menit)"):
        with st.spinner("Mengunduh data, menjalankan walk-forward, mengambil suku bunga/COT/kalender/berita..."):
            rep = agent.research(force=True)
    if not rep:
        st.info("Belum ada laporan riset. Klik tombol di atas.")
    else:
        st.caption(f"Laporan dibuat: {rep['generated_at']} (UTC)")
        for n in rep.get("notes", []):
            st.warning(n)
        rows = []
        for p, d in rep["pairs"].items():
            o, sn = d.get("oos", {}), d.get("snapshot", {})
            rows.append({"Pair": p, "Status": {"approved": "✅ approved", "watch": "🟡 watch (risiko 50%)",
                                                "rejected": "⛔ rejected"}.get(d["status"], d["status"]),
                         "OOS trade": o.get("trades"), "OOS profit factor": o.get("profit_factor"),
                         "OOS return": o.get("total_return"), "OOS maxDD": o.get("max_drawdown"),
                         "Skor tren": sn.get("trend_score"), "ADX": sn.get("adx"),
                         "Carry long (%/thn)": d.get("carry_long_pct"), "Sentimen berita": d.get("sentiment"),
                         "Crowding COT": "; ".join(d.get("crowding", [])), "Parameter": str(d.get("params"))})
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        st.caption("OOS = out-of-sample: hasil pada periode yang TIDAK dipakai saat memilih parameter. "
                   "Hanya pair 'approved'/'watch' yang boleh ditradingkan agen.")
        po = rep.get("portfolio_oos")
        if po:
            c = st.columns(4)
            c[0].metric("Portofolio OOS — total return", f"{po['total_return']:.2%}")
            c[1].metric("CAGR", f"{po['cagr']:.2%}")
            c[2].metric("Max drawdown", f"{po['max_drawdown']:.2%}")
            c[3].metric("Sharpe", f"{po['sharpe']:.2f}")
            pe = pd.DataFrame({"tanggal": pd.to_datetime(list(rep["portfolio_equity"].keys())),
                               "ekuitas": list(rep["portfolio_equity"].values())})
            line_chart(pe, "tanggal", "ekuitas", "Ekuitas OOS (1 = awal)", fmt=".4f")
        ai = rep.get("ai_brief")
        st.subheader("🤖 Ringkasan riset AI")
        if isinstance(ai, dict) and ai.get("summary_id"):
            st.write(ai["summary_id"])
            st.dataframe(pd.DataFrame(ai.get("pairs", [])), width="stretch", hide_index=True)
        elif isinstance(ai, dict) and ai.get("_error"):
            st.warning(ai["_error"])
        else:
            st.caption("Tidak aktif. Isi ANTHROPIC_API_KEY di file .env untuk mengaktifkan ringkasan AI.")
        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Suku bunga kebijakan (BIS)")
            st.dataframe(pd.DataFrame(rep.get("rates", {})).T, width="stretch")
            st.subheader("Posisi spekulan COT")
            st.dataframe(pd.DataFrame(rep.get("cot", {})).T, width="stretch")
        with c2:
            st.subheader("Rilis berdampak tinggi minggu ini")
            st.dataframe(pd.DataFrame(rep.get("events", [])), width="stretch", hide_index=True)
            st.subheader("Headline terbaru")
            for h in rep.get("headlines", [])[:15]:
                st.markdown(f"- {h}")

# ---------------------------------------------------------------- RAPOR & KESIAPAN
with tab_rapor:
    st.markdown("Keputusan memakai uang nyata harus berdasarkan **bukti yang terkumpul**, bukan perasaan "
                "setelah beberapa trade untung. Tab ini membandingkan hasil nyata dengan ekspektasi riset.")
    rep_r = j.latest_research()
    eq_now = acct["equity"] if acct else 0.0
    caps_r = [r for r in capital_table(rep_r, cfg, agent.broker.mid_price, eq_now)
              if r["status"] in ("approved", "watch")] if broker_ok and rep_r else []
    need = max([r["modal_minimum"] for r in caps_r], default=None)
    g = gate(cfg, j, stage, rep_r, eq_now, need)
    if g["next"]:
        st.subheader(f"Gerbang: {STAGES[stage]} → {STAGES[g['next']]}")
        st.caption(f"Tahap ini dimulai {g['since'][:10]} ({g['days']} hari).")
        st.dataframe(pd.DataFrame([{"": "✅" if c["ok"] else "⏳", "Kriteria": c["kriteria"], "Saat ini": c["nilai"]}
                                   for c in g["criteria"]]), width="stretch", hide_index=True)
        if g["passed"]:
            st.success(f"Semua kriteria terpenuhi. Anda boleh mempertimbangkan pindah ke {STAGES[g['next']]} "
                       "dengan profil risiko Konservatif terlebih dahulu.")
        else:
            st.warning("Belum lulus. Tetap di tahap ini — kesabaran adalah bagian dari strategi.")
        if g.get("eta_years_for_trades"):
            st.info(f"⏱️ Ekspektasi riset: ±{g['expected']['trades_per_year']:.1f} trade/tahun pada pair yang lolos. "
                    f"Mengumpulkan bukti trade yang cukup butuh ±{g['eta_years_for_trades']:.1f} tahun lagi. "
                    "Strategi tren harian memang jarang trading — itu disengaja (biaya rendah, sinyal berkualitas).")
    else:
        st.subheader("Tahap: akun live")
        st.dataframe(pd.DataFrame([{"": "✅" if c["ok"] else "⚠️", "Pemeriksaan": c["kriteria"], "Saat ini": c["nilai"]}
                                   for c in g["criteria"]]), width="stretch", hide_index=True)

    st.subheader("Rapor: hasil nyata vs ekspektasi riset")
    sc, ex = g["scorecard"], g["expected"]
    rows = [{"Ukuran": "Jumlah trade selesai", "Nyata": sc["trades"],
             "Ekspektasi riset": f"±{ex['trades_per_year']:.1f}/tahun" if ex else "-"},
            {"Ukuran": "Win rate", "Nyata": f"{sc['win_rate']:.0%}" if "win_rate" in sc else "-",
             "Ekspektasi riset": f"{ex['win_rate']:.0%}" if ex else "-"},
            {"Ukuran": "Rata-rata hasil per trade (R)", "Nyata": f"{sc['avg_r']:+.2f}R" if "avg_r" in sc else "-",
             "Ekspektasi riset": f"{ex['avg_r']:+.2f}R" if ex else "-"},
            {"Ukuran": "Profit factor", "Nyata": f"{sc['profit_factor']:.2f}" if "profit_factor" in sc else "-",
             "Ekspektasi riset": "-"},
            {"Ukuran": f"Total P/L ({cfg['account_currency']})", "Nyata": f"{sc['total_pnl']:+,.2f}",
             "Ekspektasi riset": "-"}]
    st.dataframe(pd.DataFrame(rows).astype(str), width="stretch", hide_index=True)
    st.caption("R = untung/rugi dibagi risiko awal trade. +1R berarti untung sebesar risiko yang diambil. "
               "Win rate trend-following memang rendah (±35–45%); profit datang dari sedikit tren besar.")
    if sc["per_pair"]:
        st.dataframe(pd.DataFrame([{"pair": k, **v} for k, v in sc["per_pair"].items()]), width="stretch",
                     hide_index=True)

    st.subheader("🧾 Ekspor untuk pelaporan pajak (SPT)")
    st.caption("Keuntungan derivatif dilaporkan di SPT tahunan (tarif progresif PPh Pasal 17, bukan PPh final). "
               "Kurs USD/IDR memakai penutupan hari exit. Ini alat bantu pencatatan, bukan nasihat pajak.")
    exp_df = tax_export(j.trades(limit=100_000), cfg)
    if exp_df.empty:
        st.write("Belum ada trade selesai.")
    else:
        st.dataframe(yearly_summary(exp_df), width="stretch", hide_index=True)
        st.download_button("⬇️ Unduh CSV semua trade selesai", exp_df.to_csv(index=False).encode("utf-8"),
                           file_name="forex_agent_trades_pajak.csv", mime="text/csv")

# ---------------------------------------------------------------- CARRY PROSPEKTIF
with tab_carry:
    from forex_agent.carry_tracker import (CCY_PAIR, EVAL_MAX_DD, EVAL_MIN_MONTHS, EVAL_MIN_SHARPE,
                                           CarryTracker)
    st.markdown(
        "**Portofolio bayangan** strategi carry — dilacak **ke depan saja** sejak tanggal mulai, "
        "tanpa order sungguhan. Backtest sudah tidak bisa memberi bukti baru; hanya kinerja ke depan "
        "dengan swap broker Anda yang jujur. Aturan sama dengan sleeve carry varian B (lihat docs/RESEARCH.md).")
    src = None if cfg.get("broker", "paper") == "paper" else agent.broker
    tracker = CarryTracker(cfg, j, src)
    c1, c2 = st.columns(2)
    if c1.button("🔄 Perbarui pelacak sekarang", width="stretch"):
        with st.spinner("Mengambil harga, suku bunga, dan tabel swap..."):
            try:
                tracker.update()
                st.success("Diperbarui.")
            except Exception as exc:  # noqa: BLE001
                st.error(f"Gagal: {exc}")
    if c2.button("♻️ Mulai ulang dari hari ini", width="stretch"):
        st.session_state["confirm_carry_reset"] = True
    if st.session_state.get("confirm_carry_reset"):
        st.warning("Riwayat pelacakan akan dihapus. Lanjutkan?")
        a, b = st.columns(2)
        if a.button("Ya, mulai ulang"):
            tracker.reset()
            tracker.update()
            st.session_state["confirm_carry_reset"] = False
            st.rerun()
        if b.button("Batal", key="carry_cancel"):
            st.session_state["confirm_carry_reset"] = False
            st.rerun()

    stt, ev = tracker.state(), tracker.evaluation()
    if not stt:
        st.info("Belum dimulai. Klik 'Perbarui pelacak sekarang' — pelacak juga diperbarui otomatis tiap siklus agen.")
    else:
        m = st.columns(5)
        m[0].metric("Mulai", ev["start"])
        m[1].metric("Durasi", f"{ev['months']:.1f} / {EVAL_MIN_MONTHS} bln")
        m[2].metric("Return", f"{ev['total_return']:.2%}")
        m[3].metric("Max drawdown", f"{ev['max_drawdown']:.2%}")
        m[4].metric("Sharpe", f"{ev['sharpe']:.2f} ± {ev['sharpe_se']:.2f}" if "sharpe" in ev else "—",
                    help="± = galat baku; butuh bertahun-tahun data agar bermakna")
        (st.success if ev["verdict"].startswith("LULUS") else st.warning if ev["verdict"].startswith("TIDAK")
         else st.info)(ev["verdict"])
        st.caption(f"Kriteria (ditetapkan sebelumnya): ≥ {EVAL_MIN_MONTHS} bulan, Sharpe neto ≥ {EVAL_MIN_SHARPE}, "
                   f"max drawdown > {EVAL_MAX_DD:.0%}. Total swap: {ev['swap_total']:+.2%} · "
                   f"total biaya spread: {ev['cost_total']:.2%}.")
        hist = pd.DataFrame(tracker.history())
        if len(hist) > 1:
            hist["tanggal"] = pd.to_datetime(hist["date"])
            line_chart(hist[["tanggal", "nav"]], "tanggal", "nav", "NAV (1 = mulai)", fmt=".4f")
        lr = stt.get("last_rebalance", {})
        st.subheader(f"Posisi saat ini (rebalance {lr.get('date', '-')}, leverage {lr.get('leverage', '-')}x)")
        rows = [{"Mata uang": c, "Pair broker": CCY_PAIR[c],
                 "Eksposur (% NAV, + = long vs USD)": round(stt["exposures"].get(c, 0) * 100, 1),
                 "Selisih bunga vs USD (%)": lr.get("signal_pct", {}).get(c),
                 "Swap tahunan posisi ini": f"{lr.get('swap_annual', {}).get(c, 0):+.2%}"} for c in CCY_PAIR]
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        st.caption("Sumber swap: " + ", ".join(lr.get("swap_sources", [])) +
                   ". Agar akurat, isi `carry_tracker.swap_overrides` di config.yaml dengan swap broker Anda "
                   "(%/thn), atau gunakan broker MT5/OANDA agar dibaca otomatis.")

# ---------------------------------------------------------------- BACKTEST
with tab_bt:
    c1, c2, c3, c4 = st.columns(4)
    pair = c1.selectbox("Pair", cfg["universe"])
    entry = c2.selectbox("Breakout masuk (bar)", [20, 55, 100], index=1)
    exit_ = c3.selectbox("Breakout keluar (bar)", [10, 20, 50], index=1)
    stop = c4.selectbox("Stop (x ATR)", [2.0, 3.0, 4.0], index=1)
    if st.button("Jalankan backtest + walk-forward"):
        with st.spinner("Menghitung..."):
            df = get_history(pair, cfg)
            carry = carry_series(pair, fetch_rate_history(cfg))
            params = {"entry_lookback": entry, "exit_lookback": exit_, "stop_atr": stop}
            res = run_backtest(pair, df, cfg, params, carry_annual_long=carry)
            wf = walk_forward(pair, df, cfg, carry_annual_long=carry)
        m = res.metrics
        st.markdown(f"**Backtest penuh (parameter pilihan Anda — rawan bias in-sample)** · {len(df)} bar harian")
        cc = st.columns(6)
        cc[0].metric("Trade", m["trades"])
        cc[1].metric("Return", f"{m.get('total_return', 0):.2%}")
        cc[2].metric("Max DD", f"{m.get('max_drawdown', 0):.2%}")
        cc[3].metric("Win rate", f"{m.get('win_rate', 0):.0%}")
        cc[4].metric("Profit factor", f"{m.get('profit_factor', 0):.2f}")
        cc[5].metric("Sharpe", f"{m.get('sharpe', 0):.2f}")
        eqdf = res.equity.reset_index()
        eqdf.columns = ["tanggal", "ekuitas"]
        line_chart(eqdf, "tanggal", "ekuitas", "Ekuitas (1 = awal)", fmt=".4f")
        o = wf["oos_metrics"]
        st.markdown("**Walk-forward (yang lebih jujur: parameter dipilih hanya dari data masa lalu)**")
        cc = st.columns(4)
        cc[0].metric("OOS trade", o["trades"])
        cc[1].metric("OOS return", f"{o.get('total_return', 0):.2%}")
        cc[2].metric("OOS profit factor", f"{o.get('profit_factor', 0):.2f}")
        cc[3].metric("OOS max DD", f"{o.get('max_drawdown', 0):.2%}")
        st.dataframe(pd.DataFrame(wf["windows"]), width="stretch", hide_index=True)
        st.dataframe(res.trades_frame(), width="stretch", hide_index=True)

# ---------------------------------------------------------------- LOG
with tab_log:
    st.subheader("Trade")
    tr = j.trades()
    st.dataframe(pd.DataFrame(tr), width="stretch", hide_index=True) if tr else st.write("Belum ada trade.")
    closed = [t for t in tr if t["status"] == "closed" and t["pnl"] is not None]
    if closed:
        pnl = pd.Series([t["pnl"] for t in closed])
        c = st.columns(3)
        c[0].metric("Trade selesai", len(pnl))
        c[1].metric("Total P/L", f"{pnl.sum():,.2f}")
        c[2].metric("Win rate", f"{(pnl > 0).mean():.0%}")
    st.subheader("Log aktivitas")
    st.dataframe(pd.DataFrame(j.logs(300)), width="stretch", hide_index=True)

# ---------------------------------------------------------------- PENGATURAN
with tab_set:
    st.markdown("Perubahan disimpan ke `config.yaml`. Rahasia (token/password) **hanya** di file `.env`.")
    s_prof, s_broker, s_tg, s_cap, s_sim = st.tabs(["Profil risiko", "Broker & mode", "Notifikasi Telegram",
                                                    "Kalkulator modal", "Simulasi"])

    def _save(msg="Tersimpan. Memuat ulang agen..."):
        save_config(cfg)
        st.cache_resource.clear()
        st.success(msg)
        st.rerun()

    with s_prof:
        names = list(RISK_PROFILES) + ["kustom"]
        cur = cfg.get("risk_profile", "standar") if cfg.get("risk_profile") in names else "kustom"
        prof = st.radio("Profil risiko", names, index=names.index(cur),
                        format_func=lambda n: RISK_PROFILES[n]["label"] if n in RISK_PROFILES else "Kustom — atur sendiri")
        if prof in RISK_PROFILES:
            r = RISK_PROFILES[prof]["risk"]
            st.dataframe(pd.DataFrame([
                {"Aturan": "Risiko per posisi", "Nilai": f"{r['risk_per_trade']:.2%} ekuitas"},
                {"Aturan": "Maks posisi terbuka", "Nilai": r["max_open_positions"]},
                {"Aturan": "Maks total risiko terbuka", "Nilai": f"{r['max_total_risk']:.1%}"},
                {"Aturan": "Stop entry baru bila rugi harian", "Nilai": f"{r['daily_loss_limit']:.0%}"},
                {"Aturan": "Risiko dipotong 50% pada drawdown", "Nilai": f"{r['drawdown_reduce']:.0%}"},
                {"Aturan": "Kill-switch pada drawdown", "Nilai": f"{r['max_drawdown']:.0%}"},
                {"Aturan": "Maks leverage", "Nilai": f"{r['max_leverage']:.0f}x"}]).astype(str), width="stretch",
                hide_index=True)
            if st.button("💾 Terapkan profil"):
                apply_profile(cfg, prof)
                _save()
        else:
            with st.form("custom_risk"):
                risk = st.slider("Risiko per posisi (% ekuitas)", 0.1, 1.0, min(cfg["risk"]["risk_per_trade"] * 100, 1.0), 0.05,
                                 help="Dibatasi maks 1%: riset menunjukkan risiko lebih besar menaikkan peluang kebangkrutan.")
                maxpos = st.slider("Maks posisi terbuka", 1, 8, cfg["risk"]["max_open_positions"])
                maxdd = st.slider("Kill-switch drawdown (%)", 5, 30, int(cfg["risk"]["max_drawdown"] * 100))
                if st.form_submit_button("💾 Simpan"):
                    cfg["risk"].update(risk_per_trade=risk / 100, max_open_positions=maxpos, max_drawdown=maxdd / 100,
                                       drawdown_reduce=min(cfg["risk"]["drawdown_reduce"], maxdd / 200))
                    cfg["risk_profile"] = "kustom"
                    _save()

    with s_broker:
        with st.form("broker_form"):
            broker = st.selectbox("Broker", ["paper", "mt5", "oanda"], index=["paper", "mt5", "oanda"].index(cfg["broker"]),
                                  help="paper = simulasi lokal; mt5 = MetaTrader 5 (Windows); oanda = OANDA v20 (practice)")
            mode = st.radio("Mode eksekusi", ["approval", "auto"], index=0 if cfg["mode"] == "approval" else 1,
                            format_func=lambda m: "Persetujuan manual (disarankan)" if m == "approval" else "Otomatis penuh")
            universe = st.multiselect("Pair yang diriset", ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF",
                                                           "NZDUSD", "EURJPY", "GBPJPY", "AUDJPY", "EURGBP"],
                                      default=cfg["universe"],
                                      help="Menambah pair = lebih banyak uji = lebih besar peluang 'lolos karena kebetulan'.")
            confirmed = st.checkbox("Broker saya sudah mengonfirmasi TERTULIS bahwa bot otomatis via MT5/API diizinkan "
                                    "(PADG BI 26/2025 Pasal 31–33)",
                                    value=bool((cfg.get("compliance") or {}).get("broker_confirmed_bot")))
            live_ack = st.checkbox("Saya memahami risiko akun LIVE (wajib untuk mode otomatis di akun nyata)",
                                   value=bool(cfg.get("i_understand_live_risk", False)))
            if st.form_submit_button("💾 Simpan"):
                if mode == "auto" and broker != "paper" and not confirmed:
                    st.error("Mode otomatis di broker nyata memerlukan konfirmasi tertulis broker. "
                             "Gunakan mode persetujuan manual sampai konfirmasi diperoleh.")
                else:
                    cfg.update(broker=broker, mode=mode, universe=universe, i_understand_live_risk=live_ack)
                    cfg.setdefault("compliance", {})["broker_confirmed_bot"] = confirmed
                    _save()
        if stage != "live":
            g2 = gate(cfg, j, stage, j.latest_research(), acct["equity"] if acct else 0.0, None)
            if g2["next"] and not g2["passed"]:
                st.warning(f"Kriteria kelulusan ke {STAGES[g2['next']]} belum terpenuhi "
                           f"({sum(c['ok'] for c in g2['criteria'])}/{len(g2['criteria'])}). Lihat tab Rapor & Kesiapan "
                           "sebelum mengganti broker.")
        st.markdown("#### MetaTrader 5")
        with st.form("mt5_form"):
            mc = cfg["mt5"]
            c1, c2, c3 = st.columns(3)
            login = c1.number_input("Nomor akun (login)", 0, 10**12, int(mc.get("login") or 0), step=1)
            server = c2.text_input("Server", value=mc.get("server", ""), help="Persis seperti di jendela login MT5, mis. 'NamaBroker-Demo'")
            suffix = c3.text_input("Akhiran simbol", value=mc.get("symbol_suffix", ""),
                                   help="Kosongkan untuk deteksi otomatis. Contoh: '.m' bila simbol broker 'EURUSD.m'")
            acct_type = st.radio("Tipe akun", ["standard", "cent"], index=0 if cfg.get("account_type", "standard") != "cent" else 1,
                                 horizontal=True,
                                 format_func=lambda t: "Standar (0,01 lot = 1.000 unit)" if t == "standard"
                                 else "Cent (0,01 lot = 10 unit — modal minimum 100× lebih kecil)")
            if st.form_submit_button("💾 Simpan pengaturan MT5"):
                mc.update(login=int(login), server=server.strip(), symbol_suffix=suffix.strip())
                cfg["account_type"] = acct_type
                units = 10 if acct_type == "cent" else 1000
                cfg["risk"].update(min_units=units, lot_step_units=units)
                _save()
        if cfg.get("account_type") == "cent":
            st.warning("⚖️ Akun cent memungkinkan modal kecil, tetapi PADG BI 26/2025 Pasal 9 menetapkan ukuran kontrak "
                       "100.000 unit dengan lot minimum 0,01 — akun cent umumnya hanya tersedia di broker **offshore yang "
                       "tidak berizin BI** (tanpa perlindungan hukum Indonesia). Pakai untuk belajar dengan uang kecil, "
                       "bukan untuk modal besar.")
        st.caption("Password MT5 disimpan HANYA di file .env (`MT5_PASSWORD=...`). Paket MetaTrader5 hanya berjalan di "
                   "Windows dengan terminal MT5 terbuka & tombol **Algo Trading** menyala hijau.")
        if st.button("🩺 Periksa koneksi MT5"):
            from forex_agent.brokers.mt5 import diagnose
            with st.spinner("Memeriksa terminal, akun, dan simbol..."):
                res = diagnose(cfg)
            for stt, msg in res:
                {"ok": st.success, "warn": st.warning, "fail": st.error}[stt](msg)
        st.caption("OANDA (practice): `OANDA_API_TOKEN` & `OANDA_ACCOUNT_ID` di .env.")

    with s_tg:
        tg = cfg.setdefault("notifications", {}).setdefault("telegram", {})
        st.markdown(
            "1. Di Telegram, buka **@BotFather** → `/newbot` → salin token.\n"
            "2. Tulis `TELEGRAM_BOT_TOKEN=token_anda` di file `.env`, lalu muat ulang halaman ini.\n"
            "3. Kirim pesan apa saja (mis. `halo`) ke bot Anda, lalu klik **Cari chat ID**.\n"
            "4. Aktifkan, simpan, lalu jalankan agen latar belakang (`python -m forex_agent run`) — tombol "
            "Setujui/Tolak di Telegram diproses oleh proses itu.")
        n = Notifier(cfg, j)
        st.write("Token bot:", "✅ ditemukan di .env" if n.token else "❌ belum ada")
        if n.token and st.button("🔎 Cari chat ID"):
            try:
                found = n.discover_chat_ids()
                st.write(found or "Tidak ada pesan. Kirim pesan ke bot Anda dulu.")
                if found:
                    tg["chat_id"] = str(found[0]["chat_id"])
            except Exception as exc:  # noqa: BLE001
                st.error(f"Gagal menghubungi Telegram: {exc}")
        with st.form("tg_form"):
            chat = st.text_input("Chat ID", value=str(tg.get("chat_id", "")))
            enabled = st.checkbox("Aktifkan notifikasi", value=bool(tg.get("enabled")))
            evs = st.multiselect("Kirim notifikasi untuk", ["signal", "trade", "risk", "daily", "error"],
                                 default=tg.get("events", ["signal", "trade", "risk", "daily", "error"]),
                                 format_func={"signal": "Sinyal baru (dengan tombol Setujui/Tolak)",
                                              "trade": "Eksekusi & penutupan posisi", "risk": "Peringatan risiko/kill-switch",
                                              "daily": "Ringkasan harian (±07:00 WIB)", "error": "Gangguan sistem"}.get)
            if st.form_submit_button("💾 Simpan"):
                tg.update(chat_id=chat.strip(), enabled=enabled, events=evs)
                _save()
        if n.enabled and st.button("📨 Kirim pesan uji"):
            st.write("Terkirim ✅" if n.send("✅ Uji notifikasi Forex Agent berhasil.") else "Gagal — lihat tab Log.")

    with s_cap:
        st.markdown("Lot terkecil broker ritel = **0,01 lot (1.000 unit)**. Dengan stop berbasis ATR harian, "
                    "modal minimum agar 1 lot minimum tetap dalam batas risiko adalah:")
        rep_c = j.latest_research()
        if rep_c and broker_ok:
            eq_in = st.number_input(f"Modal yang Anda rencanakan ({cfg['account_currency']})", 100.0, 10_000_000.0,
                                    float(acct["equity"]) if acct else 10_000.0, step=500.0)
            rows = capital_table(rep_c, cfg, agent.broker.mid_price, eq_in)
            st.dataframe(pd.DataFrame([{"Pair": r["pair"], "Status riset": r["status"], "Stop (pip)": r["stop_pip"],
                                        "Risiko efektif": f"{r['risiko_efektif']:.2%}"
                                        + ("" if r["status"] != "rejected" else " (seandainya lolos)"),
                                        f"Modal minimum ({cfg['account_currency']})": f"{r['modal_minimum']:,.0f}",
                                        "≈ Rupiah": idr(r["modal_minimum"]),
                                        "Modal Anda cukup?": "✅" if r["cukup"] else "❌"} for r in rows]),
                         width="stretch", hide_index=True)
            st.caption("Jika modal belum cukup, jangan menaikkan risiko per posisi — itu jalan tercepat menuju "
                       "kerugian besar. Tetap di simulasi sambil menabung modal, atau pilih broker dengan lot lebih kecil "
                       "(beberapa broker menyediakan akun cent/nano).")
        else:
            st.write("Jalankan riset terlebih dahulu.")

    with s_sim:
        st.markdown("Akun simulasi (paper) memakai harga nyata dengan spread & slippage tersimulasi.")
        with st.form("sim_form"):
            bal = st.number_input(f"Modal awal simulasi ({cfg['account_currency']})", 100.0, 10_000_000.0,
                                  float(cfg["paper_starting_balance"]), step=500.0)
            st.caption("Perubahan modal baru berlaku setelah akun simulasi di-reset.")
            if st.form_submit_button("💾 Simpan"):
                cfg["paper_starting_balance"] = bal
                _save()
        if st.button("♻️ Reset akun simulasi"):
            st.session_state["confirm_sim_reset"] = True
        if st.session_state.get("confirm_sim_reset"):
            st.warning("Semua posisi simulasi, riwayat ekuitas, dan trade paper akan dihapus. Lanjutkan?")
            a, b = st.columns(2)
            if a.button("Ya, reset"):
                reset_paper_account(j, cfg)
                st.session_state["confirm_sim_reset"] = False
                st.cache_resource.clear()
                st.rerun()
            if b.button("Batal", key="sim_cancel"):
                st.session_state["confirm_sim_reset"] = False
                st.rerun()
