# 💱 Forex Agent — riset dulu, baru trading

Agen trading forex sederhana yang **meriset dulu** (validasi walk-forward, suku bunga, posisi COT, kalender ekonomi, berita, opsional ringkasan AI) dan **baru membeli/menjual** bila ada bukti, dengan manajemen risiko yang ketat. Dilengkapi antarmuka web sederhana.

> ⚠️ **Peringatan penting.** Trading forex berleverage berisiko tinggi: 74–89% akun ritel CFD merugi (ESMA). **Tidak ada sistem yang menjamin profit**, termasuk yang ini. Riset kami menemukan bahwa strategi FX sederhana sebagian besar **tidak profitabel sejak 2016** setelah biaya (lihat [docs/RESEARCH.md](docs/RESEARCH.md)). Sistem ini dirancang untuk **tidak trading bila tidak ada bukti**. Mulailah dengan mode simulasi (paper) / demo minimal 3–6 bulan.

## Isi
- [`docs/RESEARCH.md`](docs/RESEARCH.md) — laporan riset mendalam (platform, regulasi Indonesia, bukti akademis strategi, hasil uji kami).
- [`docs/PRODUCT.md`](docs/PRODUCT.md) — tinjauan produk: persona, prinsip, temuan audit, metrik, roadmap.
- `scripts/windows/` — peluncur Windows (pasang, buka UI, jalankan agen).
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

## Yang perlu Anda ketahui sebelum mulai
- **Modal minimum.** Lot terkecil broker = 0,01 lot. Dengan stop berbasis ATR harian, modal minimum agar agen bisa trading sesuai aturan risikonya adalah **±Rp46–90 juta per pair** pada profil Standar, dan dua kali lipat pada profil Konservatif. Cek angka terbaru di **Pengaturan → Kalkulator modal**. Di bawah itu, agen menolak sinyal dan tidak menaikkan risiko.
- **Frekuensi rendah.** Pada pair yang lolos riset saat ini, ekspektasinya ±3–4 trade per tahun. Itu disengaja.
- **Jalur aman.** Simulasi → demo → live, masing-masing dengan **gerbang kelulusan** di tab **🎓 Rapor & Kesiapan**.

## Instalasi
**Windows (disarankan, termasuk untuk MT5):** klik dua kali `scripts\windows\pasang.bat`, lalu `mulai_ui.bat`. Agar agen berjalan terus dan menerima perintah Telegram, jalankan `mulai_agen.bat`. Untuk menyala otomatis saat login, daftarkan di Task Scheduler (petunjuk ada di dalam file).

**Manual (semua OS).** Butuh Python 3.10+.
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
```bash
python -m forex_agent carry
```
```bash
python -m forex_agent hari-ini
```
```bash
python -m forex_agent kesiapan
```

## Antarmuka
| Tab | Isi |
|---|---|
| 🏠 Beranda | **Hari ini** dalam bahasa awam: kesehatan agen, hasil riset, tindakan yang Anda perlukan, dan *apa yang ditunggu agen* (mis. "BUY bila harga TUTUP di atas 1.44811"). Juga ekuitas (USD & Rupiah), peringatan modal, dan posisi terbuka. |
| 🔔 Sinyal | Setujui atau tolak sinyal, beserta alasan lengkapnya. |
| 🔬 Riset | Hasil walk-forward per pair, suku bunga, COT, kalender, berita, ringkasan AI. |
| 🎓 Rapor & Kesiapan | Gerbang kelulusan Paper → Demo → Live, rapor hasil nyata vs ekspektasi riset, dan **ekspor CSV untuk SPT** (P/L dalam Rupiah). |
| 📈 Carry | Pelacak prospektif strategi carry. |
| ⚙️ Pengaturan | Profil risiko (Konservatif/Standar/Kustom), broker & mode, Telegram, kalkulator modal, reset simulasi. |

## Notifikasi & persetujuan lewat Telegram
1. Buat bot di **@BotFather** dan tulis `TELEGRAM_BOT_TOKEN=...` di `.env`.
2. Kirim pesan apa saja ke bot Anda, lalu buka **Pengaturan → Notifikasi Telegram → Cari chat ID** (atau jalankan `python -m forex_agent telegram-setup`). Aktifkan, lalu simpan.
3. Jalankan agen latar belakang (`python -m forex_agent run` / `mulai_agen.bat`).

Anda akan menerima:
- sinyal baru dengan tombol **✅ Setujui / ❌ Tolak**;
- notifikasi eksekusi dan penutupan posisi;
- peringatan kill-switch dan gangguan sistem;
- ringkasan harian sekitar 07:00 WIB.

Perintah: `/status`, `/hari_ini`, `/sinyal`, `/jeda`, `/lanjut`. Hanya chat ID yang terdaftar yang dilayani.

## Pelacak carry prospektif (portofolio bayangan)
Strategi carry gagal di backtest dengan biaya ritel, tetapi komponen carry-nya positif untuk biaya institusi (lihat `docs/RESEARCH.md` §4.3). Bukti baru yang jujur hanya bisa datang dari kinerja **ke depan**. Karena itu agen melacak portofolio carry bayangan:
- dimulai dari hari pertama dijalankan (NAV = 1,0), **tanpa backfill** dan **tanpa order sungguhan**;
- aturan sama persis dengan sleeve carry yang dibekukan: 8 mata uang vs USD, rebalance bulanan, netral-dolar, target volatilitas 8%;
- swap memakai **tabel broker Anda**: dibaca otomatis dari MT5/OANDA, atau isi manual `carry_tracker.swap_overrides` di `config.yaml` (%/thn, + = diterima). Tanpa itu dipakai model: selisih suku bunga BIS − markup 1%;
- diperbarui otomatis setiap siklus agen; lihat tab **📈 Carry (prospektif)**;
- kriteria (ditetapkan sebelumnya): minimal **24 bulan**, Sharpe neto ≥ 0,3, max drawdown > −20%. Sebelum itu, hasil apa pun dianggap terlalu dini.

## Memilih platform
| Tahap | Broker | Pengaturan |
|---|---|---|
| 1. Simulasi (default) | `paper` — harga nyata Yahoo, spread & slippage disimulasikan | tidak perlu akun |
| 2. Demo | `mt5` — akun demo MT5 di broker berizin; jalankan di **Windows** dengan terminal MT5 terbuka; `pip install MetaTrader5` | isi `mt5.login`, `mt5.server`, `MT5_PASSWORD` di `.env`; isi `symbol_suffix` bila broker memakai akhiran simbol (mis. `EURUSD.m`) |
| 2b. Demo alternatif | `oanda` — akun **practice** OANDA v20 (bila bisa dibuat) | `OANDA_API_TOKEN`, `OANDA_ACCOUNT_ID` |
| 3. Live | `mt5` di broker berizin Indonesia | Biarkan `mode: approval` sampai broker mengonfirmasi tertulis bahwa bot otomatis diizinkan (PADG BI 26/2025 Pasal 31–33). Mode `auto` di akun live butuh `i_understand_live_risk: true`. |

### Panduan penyiapan MetaTrader 5 (Windows)
1. **Pilih broker berizin** (cek di bappebti.go.id dan direktori perizinan Bank Indonesia). Buka **akun demo** dulu.
2. **Pasang terminal MT5** dari situs broker Anda, lalu login dengan akun demo. Biarkan terminal tetap terbuka.
3. Nyalakan tombol **Algo Trading** di toolbar MT5 sampai hijau. Cek juga *Tools → Options → Expert Advisors → Allow algorithmic trading*.
4. Lihat nama simbol di **Market Watch** (Ctrl+M). Kalau namanya seperti `EURUSD.m` atau `EURUSDc`, catat akhirannya (`.m`, `c`). Agen juga mencoba mendeteksinya otomatis.
5. Di UI → **Pengaturan → Broker & mode**:
   - isi nomor akun, server, dan akhiran simbol;
   - pilih tipe akun;
   - tulis `MT5_PASSWORD=...` di `.env`;
   - pilih broker `mt5`.
6. Klik **🩺 Periksa koneksi MT5**, atau jalankan:
```bash
python -m forex_agent cek-mt5
```
   Pemeriksa ini mengecek:
   - koneksi ke terminal dan apakah Algo Trading menyala;
   - jenis akun (demo/live) dan kesesuaian mata uang akun;
   - simbol tiap pair;
   - lot minimum dan kelipatannya;
   - spread saat ini.

   Perbaiki semua yang bertanda ❌ sebelum lanjut.
7. Biarkan mode **persetujuan manual**. Untung/rugi posisi yang ditutup stop-loss di server broker diambil dari **riwayat deal MT5**, termasuk swap dan komisi.

**Akun cent.** Di akun cent, 0,01 lot hanya 10 unit, jadi modal minimum turun sekitar 100× (±Rp0,5–1 juta per pair). Pilih *Cent* di Pengaturan; agen mengonversi saldo sen (USC) ke USD secara otomatis. ⚖️ Akun cent umumnya hanya ada di broker **offshore yang tidak berizin BI**, karena PADG 26/2025 Pasal 9 menetapkan kontrak 100.000 unit. Pakai untuk belajar dengan uang kecil saja.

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
