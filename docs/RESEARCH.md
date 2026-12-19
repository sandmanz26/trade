# Laporan Riset Mendalam: Membangun Agen Trading Forex Otomatis dari Indonesia

*Disusun 19 Desember 2026. Riset dilakukan dua gelombang: gelombang 1 untuk pemetaan (platform, strategi, data), gelombang 2 untuk verifikasi kritis dan pengujian ulang. Ditambah pengujian empiris sendiri pada data harga 2011–2026.*

**Label keyakinan:** **[V]** terverifikasi dari sumber primer · **[S]** sumber sekunder · **[O]** opini/penilaian analis · **[U]** belum bisa diverifikasi.

---

## Ringkasan eksekutif (baca ini dulu)

1. **Tidak ada sistem yang bisa menjamin profit.** 74–89% akun ritel CFD/forex merugi (ESMA 2018) [V]. Penyebab utama: leverage berlebih, overtrading di timeframe pendek, dan tidak ada *edge* yang terukur.
2. **Sumber return FX yang paling banyak bukti akademisnya**: *trend-following/time-series momentum*, *carry*, dan *value*. **Namun ketiganya melemah tajam setelah dipublikasikan.** Hutchinson et al. (2022) menemukan Sharpe out-of-sample neto sejak ~2010: momentum −0,18, momentum cross-sectional −0,77, carry −0,10, value +0,28 (tidak signifikan) [V].
3. **Uji kami sendiri mengonfirmasi hal ini.** Pada 7 pair major, strategi trend-following breakout dan benchmark TSMOM murni sama-sama **negatif sejak 2016** setelah biaya. Tiga varian alternatif yang ditetapkan sebelumnya dari literatur (Dollar Carry; Carry+Value+Momentum 1/N; TSMOM multi-aset) juga **tidak lolos** kriteria yang kami tetapkan sebelum pengujian. Biaya ritel (terutama markup swap broker) adalah faktor penentu: varian kombinasi faktor hanya Sharpe +0,09 bahkan tanpa biaya, dan −0,34 dengan biaya ritel.
4. **Karena itu sistem dibangun "riset dulu, baru trading"**: agen hanya boleh membuka posisi pada pair yang lolos validasi walk-forward out-of-sample, dengan risiko kecil (0,5%/posisi) dan banyak rem pengaman. Saat ini hanya **USDCAD** yang berstatus *watch* (bukti lemah → risiko 50%). Ini perilaku yang disengaja: **tidak ada bukti = tidak trading.**
5. **Platform untuk pengguna di Indonesia**: MetaTrader 5 + paket Python resmi `MetaTrader5` (hanya Windows) di **broker berizin**. OANDA v20 API **tidak tersedia** untuk divisi yang melayani Indonesia (OANDA Global Markets/BVI) [V].
6. **Regulasi**: sejak 10 Jan 2025 derivatif valas (PUVA) diawasi **Bank Indonesia**, bukan OJK [V]. PADG 26/2025 (berlaku 1 Des 2025) mengatur "Expert Advisor" (robot trading). Broker wajib memastikan EA yang dipakai nasabah berasal dari *Penasihat Derivatif PUVA* yang disetujui BI (Pasal 33), dengan batas transisi 1 Okt 2027 bagi pemegang izin lama [V]. **Bot buatan sendiri kemungkinan besar termasuk definisi ini — minta konfirmasi tertulis broker sebelum memakai mode otomatis di akun nyata.**
7. **Ekspektasi realistis** (bila suatu saat ada strategi yang lolos): Sharpe 0,2–0,5; ~2–6%/tahun pada volatilitas 8–10%; drawdown maksimum 15–30%; periode datar atau rugi bertahun-tahun adalah normal [O, berbasis literatur].

---

## 1. Platform & API

| Platform | Akses dari Indonesia | Python | Catatan |
|---|---|---|---|
| **MetaTrader 5** + `MetaTrader5` (PyPI) | ✅ Ditawarkan broker lokal berizin dan OANDA Global Markets | Resmi, **hanya wheel Windows** (`win_amd64`), butuh terminal MT5 berjalan [V] | Jalur paling praktis. Fungsi kunci: `initialize`, `copy_rates_from_pos`, `symbol_info_tick`, `order_send` (sukses = `retcode 10009`), `positions_get`. Cek `symbol_info().filling_mode` karena FOK/IOC/RETURN berbeda per broker. Butuh PC/VPS Windows. |
| **OANDA v20 REST** | ❌ Live: v20 "tersedia untuk semua divisi **kecuali OANDA Global Markets**", dan Indonesia dilayani OGM (BVI) [V]. Demo/practice: [U] | `requests`, `v20`, `oandapyV20` | API paling bersih (practice `api-fxpractice.oanda.com`, 120 req/detik, maks 5000 candle). Berguna untuk pengembangan jika akun practice bisa dibuat. |
| **cTrader Open API** | Hanya via broker afiliasi cTrader; tidak ditemukan broker berizin Indonesia [U] | `ctrader-open-api` (Twisted, async) | Lebih sulit untuk pemula. |
| **Interactive Brokers** | Menerima residen Indonesia (entitas AS) [V/S] | `ib_async` | Spot FX nyata (IdealPro), tapi minimum order USD 25.000; harus menjalankan TWS/Gateway; bukan berizin Indonesia. |

**Rekomendasi:**
- **Belajar & demo**: mode **paper** bawaan sistem ini (simulasi dengan harga nyata) → lalu akun **demo MT5** di broker berizin.
- **Live**: broker berizin di Indonesia yang menyediakan MT5, dijalankan dari PC/VPS Windows. Keuntungan: perlindungan hukum, dana nasabah tersegregasi, deposit rupiah, tidak terkena pemblokiran domain. Broker offshore memang lebih murah dan ramah API, tetapi tanpa perlindungan hukum Indonesia; Bappebti memblokir 1.046 domain trading ilegal pada 2024 [S].
- Sebelum deposit, minta **konfirmasi tertulis** broker: (1) apakah bot Python via MT5 diizinkan; (2) apakah terkena PADG 26/2025 Pasal 32–33; (3) spread, komisi, swap, leverage aktual.
- Cek izin broker di bappebti.go.id dan direktori perizinan BI (https://www.bi.go.id/id/layanan/informasi-perizinan/pasar-keuangan/default.aspx). Contoh broker lokal ber-MT5 yang disebut sumber sekunder: Monex (MIFX), Didimax [S] — verifikasi sendiri.

## 2. Regulasi & pajak di Indonesia

- **Pengawas** [V]: berdasarkan UU P2SK (4/2023) dan PP 49/2024, sejak **10 Jan 2025** Bappebti menyerahkan derivatif keuangan berbasis pasar uang & valas (PUVA) ke **Bank Indonesia**; derivatif berbasis efek dan aset kripto ke **OJK**. Derivatif komoditas (emas, minyak) kemungkinan masih di Bappebti [O].
- **PADG 26/2025** [V] (berlaku 1 Des 2025): mencakup kontrak berjangka dan **CFD** (termasuk *rolling spot* FX). Ukuran kontrak 100.000 unit base; lot minimum 1/0,1/0,01. Pasangan mata uang: mayor dengan mayor, atau mata uang lain dengan USD. Kurs konversi IDR: mengambang (JISDOR) atau tetap Rp14.000/15.000/16.000.
- **Expert Advisor** [V]: Pasal 31 mendefinisikan EA sebagai perangkat berbasis algoritma yang bisa beroperasi otomatis (buka/tutup posisi, SL/TP, indikator, eksekusi skrip, backtesting). Pasal 32(3): *penyedia* EA wajib memastikan nasabah mampu menyetor margin ≥ Rp50 juta. Pasal 33: broker wajib memastikan EA nasabah berasal dari Penasihat Derivatif PUVA yang disetujui BI. Pemegang izin lama punya waktu sampai **1 Okt 2027** (Pasal 291).
  - **Implikasi** [O]: skrip Python milik sendiri yang mengeksekusi otomatis cukup mungkin termasuk definisi ini. Jalur paling aman: **mode persetujuan manual** (bot memberi sinyal, Anda yang mengeksekusi) di akun nyata, dan otomatisasi penuh hanya di demo — sampai broker mengonfirmasi tertulis. Itulah sebabnya sistem ini default ke `mode: approval`.
- **Leverage**: angka 1:100 yang sering dikutip **tidak ditemukan** di aturan primer; margin diatur rule book bursa/kliring [U]. Sistem ini membatasi leverage efektif sendiri (default maks 3x).
- **Pajak** [V/S]: keuntungan derivatif **bukan** PPh final; dilaporkan di SPT tahunan dengan tarif progresif Pasal 17. DJP sedang mengkaji PPh final (Nov 2026) — pantau perubahannya. Konsultasikan dengan konsultan pajak.

## 3. Apa kata riset tentang strategi FX

### 3.1 Sumber return yang terdokumentasi
- **Trend / time-series momentum**: Moskowitz-Ooi-Pedersen (2012) — profit di semua 58 pasar uji, portofolio multi-aset Sharpe > 1 (1985–2009) [V]. Satu pasar saja rata-rata Sharpe ~0,4 (Hurst-Ooi-Pedersen) [V]. Tren horizon pendek melemah signifikan; horizon panjang lebih tahan (Lempérière et al. 2014) [V].
- **Carry**: premi nyata tetapi rawan *crash* — volatilitas FX global menjelaskan >90% return carry (Menkhoff et al. 2012) [V]; *unwind* carry yen Agustus 2024 (BIS Bulletin 90) [V].
- **Value (PPP)**: Sharpe ~0,5 historis, satu-satunya faktor dengan Sharpe OOS positif pasca-2010 (tidak signifikan) [V].
- **Kombinasi 1/N** carry+value+momentum: Sharpe ~0,5 s.d. 2020, mengalahkan kombinasi yang dioptimasi (0,35) — **optimasi berlebih merusak** (Ranganathan et al. 2023) [V].

### 3.2 Peluruhan setelah publikasi
- Hutchinson et al. (2022): Sharpe rata-rata 252 varian strategi FX turun dari +0,39 (in-sample) ke −0,32 (out-of-sample) [V].
- Neely-Weller-Ulrich (2009): profit aturan MA/filter di FX "menghilang pada awal 1990-an" [V].
- Indeks: SG Trend turun 20,4% (Mei 2024–Mei 2025) [V]; ETF carry G10 (DBV) dilikuidasi 2023 [V]; Citi: carry DM "tidak menghasilkan uang" sejak krisis 2008 (namun +4% di 2026) [V].

### 3.3 Indikator teknikal populer
- MA crossover & Donchian = variasi pengukuran TSMOM; edge di major tipis dan episodik [O].
- RSI *mean-reversion* harian pada major: tidak ada dukungan akademis yang kuat [O].
- Hsu-Taylor-Wang (2016): prediktabilitas ada, tetapi terkonsentrasi di subperiode tertentu dan pasar berkembang [V].

### 3.4 Data berita, sentimen, makro
- **COT CFTC**: perubahan posisi spekulan *mengikuti* harga, tidak memprediksi minggu berikutnya (NY Fed; Bundesbank) [V] → dipakai hanya sebagai **penanda crowding** (pengurang risiko).
- **Kalender ekonomi**: rilis makro menyebabkan lonjakan harga & spread melebar (Andersen et al. 2003) [V] → dipakai sebagai **blackout entry**.
- **Sentimen LLM**: riset SNB (2025) menjanjikan untuk klasifikasi sentimen FX [V], tetapi bukti trading masih awal → dipakai hanya sebagai **penasihat** yang boleh mengurangi risiko/memveto, tidak pernah menambah.

### 3.5 Manajemen risiko berbasis bukti
- Ukuran posisi berbasis volatilitas (ATR) dipakai di semua riset TSMOM [V]. Stop-loss menambah nilai hanya bila ada momentum (Kaminski-Lo 2014) [V] → stop ATR cocok untuk strategi tren.
- Batas leverage menurunkan kerugian trader leverage tinggi 40% (Heimer-Simsek 2018) [V].
- Pair USD sangat berkorelasi (EURUSD/GBPUSD/AUDUSD/NZDUSD) → batasi eksposur searah per mata uang [O].

### 3.6 Jebakan backtest
- *Data snooping*: makin banyak varian diuji, makin besar Sharpe palsu. Gunakan **Deflated Sharpe Ratio** (Bailey & López de Prado 2014) dan haircut uji ganda (Harvey-Liu 2015) [V].
- Wajib: walk-forward, biaya realistis (spread, slippage, **swap broker**), uji subperiode, demo 3–6 bulan sebelum live [O].

## 4. Hasil pengujian empiris kami

Data: Yahoo Finance harian 2011–2026 (dibersihkan dari tick palsu), spread 1–2 pip + slippage 0,3 pip per sisi, swap dari suku bunga historis BIS + markup broker 1%/tahun.

### 4.1 Benchmark TSMOM murni (rata-rata sinyal 3/6/12 bulan, target vol 10%) — 7 major
| Periode | Sharpe portofolio |
|---|---|
| 2012–2015 | **+0,59** |
| 2016–2020 | −0,27 |
| 2021–2026 | −0,26 |

### 4.2 Strategi agen (breakout Donchian + filter tren multi-horizon + trailing ATR), walk-forward 4 thn latih / 1 thn uji
| Pair | Status | Trade OOS | Profit factor OOS | Return OOS* |
|---|---|---|---|---|
| EURUSD | rejected | 36 | 0,80 | −1,8% |
| GBPUSD | rejected | 38 | 0,55 | −3,6% |
| USDJPY | rejected | 39 | 0,75 | −1,6% |
| AUDUSD | rejected | 38 | 0,29 | −7,0% |
| **USDCAD** | **watch** | 35 | 1,45 | +1,9% |
| USDCHF | rejected | 32 | 0,60 | −3,5% |
| NZDUSD | rejected | 40 | 0,60 | −3,2% |

\*pada risiko 0,5% per trade, periode OOS ~2016–2026. Catatan: dengan 7 pair diuji, satu pair "lolos" bisa terjadi karena kebetulan — itu sebabnya USDCAD hanya berstatus *watch* (SQN 0,58 < 1), risiko dipotong 50%. Hasil terbaru selalu tersedia di tab **Riset** UI.

### 4.3 Varian yang ditetapkan sebelumnya (diuji sekali, tanpa tuning) — `scripts/strategy_lab.py`
Kriteria lulus (ditetapkan sebelum uji): Sharpe neto 2005–2026 ≥ 0,3 **dan** positif di ≥ 3 dari 4 subperiode.

| Varian | Sharpe 2005–26 | 2005–11 | 2012–15 | 2016–20 | 2021–26 | Max DD | Deflated Sharpe (p) | Lulus? |
|---|---|---|---|---|---|---|---|---|
| A. Dollar carry (LRV 2014), target vol 8% | −0,25 | −0,29 | −1,12 | −0,16 | +0,28 | −53% | 0,00 | ❌ |
| C. TSMOM 12 bln multi-aset (7 FX + emas, Brent, S&P500, DAX, Nikkei), target vol 10% | +0,18 | +0,31 | +0,46 | −0,10 | +0,06 | −27% | 0,16 | ❌ |
| B. Carry+Value+Momentum 1/N (8 mata uang vs USD), target vol 8% | −0,34 | −0,22 | −0,40 | −0,45 | −0,31 | −58% | 0,00 | ❌ |

**Spesifikasi varian B (dibekukan & di-commit sebelum dijalankan):** universe EUR, JPY, GBP, AUD, NZD, CAD, NOK, SEK vs USD (CHF dikecualikan); rebalance akhir bulan; *carry* = suku bunga kebijakan BIS negara i − AS; *momentum* = log(S[t−1]/S[t−12]) (12 bulan tanpa bulan terakhir); *value* = −(perubahan 5 tahun log kurs riil), kurs riil = S × CPI_i / CPI_AS dengan CPI BIS di-lag 2 bulan; tiap sleeve berbobot ranking cross-sectional netral-dolar (Σ|w| = 2), diskalakan ke volatilitas sama, dirata-rata 1/3, lalu total ke 8%/thn; biaya spread penuh per turnover, swap aktual + markup 1%/thn. Tanpa tuning. Kriteria lulus sama dengan varian lain.

**Diagnosis varian B (setelah hasil final dicatat — bukan tuning, aturan tidak diubah):**

| Komponen (Sharpe 2005–26) | Harga saja | Harga + carry, tanpa markup (institusi) |
|---|---|---|
| Carry | +0,01 | **+0,28** (positif di keempat subperiode; 2021–26: +0,83) |
| Momentum (12−1 bln) | −0,14 | −0,09 |
| Value (5 thn kurs riil) | +0,12 | −0,06 (2016–20: +0,35; 2005–11: −1,15) |

| Skenario biaya untuk kombinasi B | Sharpe 2005–26 | Max DD |
|---|---|---|
| Biaya ritel penuh (hasil resmi) | −0,34 | −58% |
| Tanpa markup swap, spread tetap | −0,02 | −34% |
| Tanpa biaya sama sekali (ideal) | +0,09 | −26% |

Tafsiran: (1) implementasi konsisten dengan literatur — carry adalah satu-satunya komponen yang positif secara konsisten, momentum FX mati sesudah 2010 (sejalan dengan Hutchinson et al.: −0,77), value hanya bekerja di sebagian periode; (2) **markup swap ritel (~1%/thn per kaki, pada eksposur kotor ~2,6x) menghabiskan ~2,6%/thn** — jauh lebih besar dari spread. Strategi faktor FX yang bekerja untuk institusi dengan biaya pendanaan murah praktis tidak bisa ditiru di akun CFD ritel. Mengadopsi "carry saja" sekarang adalah pilihan *setelah melihat data* (snooping) dan, setelah markup ritel, edge-nya juga hampir habis — karena itu **tidak** diadopsi.

Total konfigurasi yang dicatat diuji: ~11 (dipakai untuk Deflated Sharpe). **Kesimpulan jujur**: tidak ada strategi sederhana yang kami uji memiliki edge yang kuat dan stabil setelah biaya ritel pada 2016–2026. Varian C (multi-aset) paling menjanjikan dan konsisten dengan literatur — diversifikasi lintas kelas aset lebih berharga daripada mengutak-atik indikator — tetapi belum memenuhi ambang. Sesuai komitmen awal, kami **tidak** melanjutkan mencari varian "D" yang kebetulan bagus di data ini (itu justru overfitting).

## 5. Desain sistem yang dihasilkan riset

| Keputusan desain | Alasan riset |
|---|---|
| Bar harian, swing/posisi | Tren horizon panjang lebih tahan; biaya spread relatif kecil; Anda tidak butuh kecepatan |
| Skor tren multi-horizon (3/6/12 bln + EMA50/200), parameter "bulat" | TSMOM paling terdokumentasi; parameter dari literatur, bukan hasil optimasi |
| Walk-forward + status approved/watch/rejected | Mencegah trading tanpa bukti out-of-sample; grid kecil (6 kombinasi) untuk membatasi snooping |
| Risiko 0,5%/posisi, maks 3% total, maks 1,5% searah per mata uang, leverage ≤ 3x | Fixed-fractional; korelasi pair USD; batas leverage terbukti mengurangi kerugian |
| Stop ATR + trailing chandelier, tanpa TP tetap | Stop bernilai bila ada momentum; tren butuh profit dibiarkan berjalan |
| Drawdown 10% → risiko 50%; 20% → kill-switch; rugi harian 2% → stop | Kontrol drawdown |
| Blackout berita berdampak tinggi; tanpa entry Jumat malam | Lonjakan & spread lebar saat rilis; risiko gap akhir pekan |
| Filter swap merugikan > 2%/thn | Swap broker bisa lebih besar dari spread untuk posisi berhari-hari |
| COT crowding & AI hanya bisa **mengurangi** risiko | Bukti prediktif lemah; mencegah LLM menambah risiko |
| Default **paper** + **approval manual** | Keamanan & kepatuhan PADG 26/2025 |

## 6. Sumber data yang dipakai (gratis)

| Data | Sumber | Kunci API |
|---|---|---|
| Harga harian/jam | Yahoo Finance chart API (`query1.finance.yahoo.com/v8/finance/chart/EURUSD=X`) | Tidak |
| Suku bunga kebijakan 8 bank sentral | BIS WS_CBPOL (`stats.bis.org/api/v2/...`) | Tidak |
| Posisi spekulan | CFTC COT TFF via Socrata (`publicreporting.cftc.gov/resource/gpe5-46if.json`) | Tidak |
| Kalender ekonomi | ForexFactory/Fair Economy JSON mingguan (pakai pribadi; batasi polling) | Tidak |
| Berita | RSS bank sentral (Fed, ECB, BoE, BoJ, RBA, BoC, RBNZ, SNB) + Investing.com | Tidak |
| Ringkasan AI (opsional) | Claude API (`claude-opus-5-5`) | Ya (`ANTHROPIC_API_KEY`) |

## 7. Langkah berikutnya yang disarankan

1. Jalankan mode **paper** minimal 3–6 bulan; bandingkan hasil nyata dengan ekspektasi backtest.
2. Bila ingin melangkah ke strategi multi-aset (varian C), perlu broker yang menyediakan CFD emas/indeks dan uji ulang dengan **tabel swap broker Anda sendiri**.
3. Varian B sudah diuji (gagal). Jika suatu saat Anda punya akses biaya pendanaan rendah (mis. akun dengan swap mendekati suku bunga antarbank, atau futures valas), varian *carry* layak diuji ulang **secara prospektif** (paper trading ke depan), bukan dengan mengulang backtest pada data yang sama. **Sudah diterapkan**: `forex_agent/carry_tracker.py` melacak portofolio carry bayangan mulai 18 Des 2026 dengan swap broker Anda; kriteria evaluasi (≥ 24 bulan, Sharpe neto ≥ 0,3, max DD > −20%) ditetapkan sebelumnya. Catatan: dengan markup 1%/thn, swap long AUD pun negatif (−0,28%/thn) — markup broker menentukan apakah carry ritel bisa bekerja sama sekali.
4. Jangan menaikkan risiko per trade untuk "mengejar" return; itu jalur yang membuat 74–89% trader ritel rugi.

## Daftar pustaka utama
- Moskowitz, Ooi & Pedersen (2012), *Time Series Momentum*, JFE — https://econpapers.repec.org/RePEc:eee:jfinec:v:104:y:2012:i:2:p:228-250
- Hurst, Ooi & Pedersen, *A Century of Evidence on Trend-Following* — https://www.aqr.com/insights/research/journal-article/a-century-of-evidence-on-trend-following-investing
- Menkhoff, Sarno, Schmeling & Schrimpf (2012), *Carry Trades and Global FX Volatility*, JF; *Currency Momentum Strategies*, JFE — https://www.bis.org/publ/work366.pdf
- Hutchinson et al. (2022), IRFA 83 — https://ideas.repec.org/a/eee/finana/v83y2022ics1057521922002058.html
- Ranganathan, Lohre, Nolte & Braham (2023) — https://eprints.lancs.ac.uk/199225/
- Lustig, Roussanov & Verdelhan (2014), *Countercyclical Currency Risk Premia* — https://www.nber.org/papers/w16427
- Daniel, Hodrick & Lu (2017), *The Carry Trade: Risks and Drawdowns*, CFR
- Neely, Weller & Ulrich (2009), JFQA; Hsu, Taylor & Wang (2016), JIE
- Bailey & López de Prado (2014), *The Deflated Sharpe Ratio* — https://papers.ssrn.com/abstract=2460551
- Harvey & Liu (2015), *Backtesting*, JPM
- Kaminski & Lo (2014), *When do stop-loss rules stop losses?* — https://dspace.mit.edu/handle/1721.1/114876
- Heimer & Simsek (2018), *Should retail investors' leverage be limited?* — https://nber.org/papers/w24176
- Andersen, Bollerslev, Diebold & Vega (2003), AER — https://www.nber.org/papers/w8959
- ESMA (2018) — https://www.esma.europa.eu/press-news/esma-news/esma-agrees-prohibit-binary-options-and-restrict-CFDS-protect-retail-investors
- OJK/Bappebti: pengalihan pengawasan — https://ojk.go.id/id/berita-dan-kegiatan/siaran-pers/Pages/Bappebti-Kemendag-Alihkan-Tugas-Aset-Keuangan-Digital-termasuk-Aset-Kripto-serta-Derivatif-Keuangan-kepada-OJK-dan-BI.aspx
- Bank Indonesia, PADG 26/2025 — https://www.bi.go.id/en/publikasi/peraturan/Documents/PADG_262025_EN.pdf
- OANDA v20 — https://developer.oanda.com/rest-live-v20/introduction/ ; MetaTrader5 Python — https://www.mql5.com/en/docs/python_metatrader5
- BIS Bulletin 90 (carry unwind Agustus 2024) — https://www.bis.org/publ/bisbull90.htm
