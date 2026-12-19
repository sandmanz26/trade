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
from forex_agent.config import load_config, save_config
from forex_agent.data import get_history
from forex_agent.research import carry_series, fetch_rate_history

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
    line = base.mark_line(strokeWidth=2, color=color).encode(y=alt.Y(f"{y}:Q", title=title, scale=alt.Scale(zero=False)))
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
try:
    live = agent.broker.is_live
except Exception as exc:  # noqa: BLE001
    st.error(f"Broker '{cfg['broker']}' belum bisa dihubungkan: {exc}")
mode_txt = "OTOMATIS" if cfg["mode"] == "auto" else "PERSETUJUAN MANUAL"
banner = f"Broker: **{cfg['broker'].upper()}**{' — 🔴 AKUN LIVE (UANG NYATA)' if live else ' (simulasi/demo)'} · Mode: **{mode_txt}**"
(st.error if live else st.info)(banner)
st.caption("⚠️ Trading forex berleverage berisiko tinggi; 74–89% akun ritel CFD merugi (ESMA). "
           "Tidak ada sistem yang menjamin profit. Gunakan simulasi/demo minimal 3–6 bulan sebelum memakai uang nyata.")

tab_dash, tab_sig, tab_res, tab_carry, tab_bt, tab_log, tab_set = st.tabs(
    ["📊 Dashboard", "🔔 Sinyal", "🔬 Riset", "📈 Carry (prospektif)", "🧪 Backtest", "📒 Jurnal", "⚙️ Pengaturan"])

# ---------------------------------------------------------------- DASHBOARD
with tab_dash:
    c1, c2, c3 = st.columns(3)
    if c1.button("▶️ Jalankan 1 siklus sekarang", width="stretch"):
        with st.spinner("Agen bekerja (riset bila perlu, cek sinyal, kelola posisi)..."):
            res = agent.cycle()
        st.success(f"Selesai. Aksi: {', '.join(res.get('actions', [])) or 'tidak ada'}")
    paused = j.get("paused", False)
    if c2.button("▶️ Lanjutkan agen" if paused else "⏸️ Jeda agen", width="stretch"):
        j.set("paused", not paused)
        st.rerun()
    if c3.button("⛔ Tutup semua posisi agen", width="stretch", type="secondary"):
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

    try:
        acct = agent.broker.get_account()
        peak = float(j.get("peak_equity", acct["equity"]))
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Ekuitas", f"{acct['equity']:,.2f} {acct['currency']}")
        m2.metric("Saldo", f"{acct['balance']:,.2f}")
        m3.metric("Drawdown dari puncak", f"{acct['equity'] / peak - 1:.2%}" if peak else "0%")
        m4.metric("Status agen", "JEDA" if paused else "AKTIF", help=f"Siklus terakhir: {j.get('last_cycle', '-')}")
        pos = agent.broker.get_positions()
        st.subheader("Posisi terbuka")
        if pos:
            st.dataframe(pd.DataFrame(pos)[["pair", "side", "units", "entry", "stop", "unrealized_pl", "open_time"]],
                         width="stretch", hide_index=True)
        else:
            st.write("Tidak ada posisi terbuka.")
    except Exception as exc:  # noqa: BLE001
        st.warning(f"Tidak dapat membaca akun: {exc}")

    an = j.get("last_analysis")
    if an:
        st.subheader("Analisis terbaru per pair (siklus terakhir)")
        st.dataframe(pd.DataFrame(an), width="stretch", hide_index=True)
        st.caption("Agen hanya bertindak pada pair dengan boleh_trade = True (lolos riset), "
                   "dan hanya bila sinyal BUY/SELL lolos semua filter risiko.")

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

# ---------------------------------------------------------------- JURNAL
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
    with st.form("settings"):
        broker = st.selectbox("Broker", ["paper", "mt5", "oanda"], index=["paper", "mt5", "oanda"].index(cfg["broker"]),
                              help="paper = simulasi lokal; mt5 = MetaTrader 5 (Windows); oanda = OANDA v20 (practice)")
        mode = st.radio("Mode eksekusi", ["approval", "auto"], index=0 if cfg["mode"] == "approval" else 1,
                        format_func=lambda m: "Persetujuan manual (disarankan)" if m == "approval" else "Otomatis penuh")
        risk = st.slider("Risiko per posisi (% ekuitas)", 0.1, 2.0, cfg["risk"]["risk_per_trade"] * 100, 0.1)
        maxpos = st.slider("Maks posisi terbuka", 1, 8, cfg["risk"]["max_open_positions"])
        maxdd = st.slider("Kill-switch drawdown (%)", 5, 40, int(cfg["risk"]["max_drawdown"] * 100))
        universe = st.multiselect("Pair yang diriset", ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF",
                                                       "NZDUSD", "EURJPY", "GBPJPY", "AUDJPY", "EURGBP", "EURCHF"],
                                  default=cfg["universe"])
        bal = st.number_input("Modal awal simulasi (paper)", 100.0, 10_000_000.0, float(cfg["paper_starting_balance"]))
        live_ack = st.checkbox("Saya memahami risiko akun LIVE (wajib untuk mode otomatis di akun nyata)",
                               value=bool(cfg.get("i_understand_live_risk", False)))
        if st.form_submit_button("💾 Simpan"):
            cfg.update(broker=broker, mode=mode, universe=universe, paper_starting_balance=bal,
                       i_understand_live_risk=live_ack)
            cfg["risk"].update(risk_per_trade=risk / 100, max_open_positions=maxpos, max_drawdown=maxdd / 100)
            save_config(cfg)
            st.cache_resource.clear()
            st.success("Tersimpan. Memuat ulang agen...")
            st.rerun()
