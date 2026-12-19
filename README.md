# 💱 Forex Agent — riset dulu, baru trading

Agen trading forex sederhana yang **meriset dulu** (validasi walk-forward, suku bunga, posisi COT, kalender ekonomi, berita, opsional ringkasan AI) dan **baru membeli/menjual** bila ada bukti, dengan manajemen risiko yang ketat. Dilengkapi antarmuka web sederhana.

> ⚠️ **Peringatan penting.** Trading forex berleverage berisiko tinggi: 74–89% akun ritel CFD merugi (ESMA). **Tidak ada sistem yang menjamin profit**, termasuk yang ini. Riset kami menemukan bahwa strategi FX sederhana sebagian besar **tidak profitabel sejak 2016** setelah biaya (lihat [docs/RESEARCH.md](docs/RESEARCH.md)). Sistem ini dirancang untuk **tidak trading bila tidak ada bukti**. Mulailah dengan mode simulasi (paper) / demo minimal 3–6 bulan.

## Isi
- [`docs/RESEARCH.md`](docs/RESEARCH.md) — laporan riset mendalam (platform, regulasi Indonesia, bukti akademis strategi, hasil uji kami).
- `forex_agent/` — kode agen: data, strategi, backtest walk-forward, manajemen risiko, riset, broker (paper/MT5/OANDA), jurnal.
- `app.py` — antarmuka web (Streamlit).
- `scripts/strategy_lab.py` — uji satu kali varian strategi yang ditetapkan sebelumnya dari literatur.
- `tests/` — unit & integration test.

## Cara kerja agen
```
┌──────────── RISET (tiap 7 hari) ────────────┐
│ data harga → walk-forward per pair           │
│ suku bunga BIS → carry/swap                  │   status pair:
│ COT CFTC → crowding                          │   approved (risiko penuh)
│ kalender ekonomi → blackout                  │   watch    (risiko 50%)
│ berita RSS → sentimen   (opsional) AI brief  │   rejected (tidak ditradingkan)
└──────────────────────────────────────────────┘
                       ↓
┌──────────── SIKLUS (tiap 60 menit) ─────────┐
│ sinkron posisi & ekuitas                     │
│ kelola posisi: trailing stop / sinyal keluar │
│ sinyal baru (bar harian tutup)               │
│ filter: berita, Jumat malam, swap, AI veto   │
│ manajemen risiko: ukuran, korelasi, leverage,│
│   rugi harian, drawdown, kill-switch         │
│ mode auto → eksekusi | approval → antre UI   │
└──────────────────────────────────────────────┘
```
**Strategi:** trend-following breakout Donchian di bar harian, hanya searah skor tren multi-horizon (momentum 3/6/12 bulan + EMA50/200), stop & trailing berbasis ATR, tanpa target profit tetap. **Risiko default:** 0,5%/posisi, maks 4 posisi, maks 3% total risiko, maks 3 posisi searah per mata uang, leverage ≤ 3x, rugi harian 2% → stop, drawdown 10% → risiko dipotong, 20% → kill-switch.

## Instalasi
Butuh Python 3.10+.
```bash
pip install -r requirements.txt
```
```bash
cp config.example.yaml config.yaml
```
```bash
cp .env.example .env
```

## Menjalankan
Antarmuka web (buka http://localhost:8501):
```bash
streamlit run app.py
```
Agen berjalan terus di latar belakang (terminal terpisah, opsional):
```bash
python -m forex_agent run
```
Perintah lain:
```bash
python -m forex_agent research
```
```bash
python -m forex_agent once
```
```bash
python -m forex_agent status
```
```bash
python -m forex_agent backtest USDCAD
```

## Memilih platform
| Tahap | Broker | Pengaturan |
|---|---|---|
| 1. Simulasi (default) | `paper` — harga nyata Yahoo, spread & slippage disimulasikan | tidak perlu akun |
| 2. Demo | `mt5` — akun demo MT5 di broker berizin; jalankan di **Windows** dengan terminal MT5 terbuka; `pip install MetaTrader5` | isi `mt5.login`, `mt5.server`, `MT5_PASSWORD` di `.env`; isi `symbol_suffix` bila broker memakai akhiran simbol (mis. `EURUSD.m`) |
| 2b. Demo alternatif | `oanda` — akun **practice** OANDA v20 (bila bisa dibuat) | `OANDA_API_TOKEN`, `OANDA_ACCOUNT_ID` |
| 3. Live | `mt5` di broker berizin Indonesia | Biarkan `mode: approval` sampai broker mengonfirmasi tertulis bahwa bot otomatis diizinkan (PADG BI 26/2025 Pasal 31–33). Mode `auto` di akun live butuh `i_understand_live_risk: true`. |

Catatan: OANDA v20 **tidak tersedia** untuk akun live penduduk Indonesia (dilayani OANDA Global Markets). Detail di `docs/RESEARCH.md` §1–2.

## Ringkasan riset AI (opsional)
Isi `ANTHROPIC_API_KEY` di `.env` (atau masuk dengan `ant auth login`). Agen akan meminta Claude menyusun ringkasan fundamental per pair. AI **hanya penasihat**: boleh memotong risiko atau memveto entry, tidak pernah menambah risiko atau membuat order sendiri.

## Pengujian
```bash
python -m pytest -q
```

## Keamanan & batasan
- Rahasia (token/password) hanya di `.env` — file ini diabaikan git.
- Data gratis (Yahoo) tanpa jaminan; untuk live gunakan data broker (MT5/OANDA otomatis dipakai bila broker tersebut aktif untuk harga & order).
- Backtest memakai asumsi biaya; biaya nyata broker Anda (terutama **swap**) bisa lebih tinggi.
- Bukan nasihat keuangan. Anda bertanggung jawab penuh atas keputusan trading Anda.
