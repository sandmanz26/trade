# Tinjauan Produk — Forex Agent

*Head of Product review, 20 Desember 2026.*

## 1. Untuk siapa produk ini

**Persona utama: "Profesional sibuk yang ingin uangnya bekerja dengan disiplin."**
- Contoh: profesional keuangan atau pemilik usaha di Indonesia.
- Memakai laptop Windows, sehari-hari hidup di Telegram, dan berpikir dalam **Rupiah**.
- Modal yang realistis: Rp50–500 juta.
- **Tidak** ingin menatap grafik setiap hari, tetapi ingin keputusan tetap di tangannya.

**Persona sekunder yang harus dilindungi: pemula bermodal kecil** (Rp5–20 juta) yang berharap "robot cuan". Produk harus jujur kepada persona ini, bukan menjual mimpi.

**Pekerjaan yang ingin diselesaikan (jobs to be done):**
1. "Beri tahu saya *hanya* ketika ada peluang yang didukung bukti, dan jelaskan alasannya dengan bahasa saya."
2. "Lindungi modal saya dari keputusan emosional dan dari kesalahan sistem."
3. "Beri tahu saya kapan, dan apakah, aman memakai uang nyata."
4. "Permudah urusan administrasi (pajak, catatan)."

## 2. Prinsip produk
1. **Bukti sebelum aksi.** Tidak ada bukti berarti tidak trading. Itu fitur, bukan bug.
2. **Lindungi modal lebih dulu, kejar return belakangan.** Setiap batas risiko punya alasan riset.
3. **Setiap keputusan bisa dijelaskan dalam satu kalimat bahasa awam.**
4. **Manusia memegang kendali secara default.** Otomatisasi penuh harus "diperoleh" lewat bukti dan kepatuhan.
5. **Ekspektasi jujur.** Kami menampilkan angka yang mengecewakan bila memang begitu kenyataannya.
6. **Kepatuhan sejak desain.** Batasan PADG BI 26/2025 dibangun ke dalam alur kerja.

## 3. Temuan audit dan perbaikannya

| # | Temuan (sebelum) | Dampak bagi pengguna | Perbaikan (sesudah) |
|---|---|---|---|
| 1 | Paper broker mengizinkan ukuran posisi pecahan. Tidak ada konsep lot minimum. | Simulasi terlihat bisa jalan dengan modal kecil, padahal di broker nyata tidak bisa. Pengguna bermodal kecil akan terkejut saat pindah ke akun nyata, atau tergoda menaikkan risiko. | Lot minimum 0,01 dan kelipatan lot diterapkan di manajemen risiko. Sinyal **ditolak** (bukan dipaksakan) dengan pesan berapa modal yang dibutuhkan. **Kalkulator modal** per pair dalam USD dan Rupiah. Peringatan di Beranda. |
| 2 | Mode persetujuan manual tanpa notifikasi. Sinyal kedaluwarsa setelah 20 jam. | Fitur keamanan utama justru membuat sinyal terlewat, sehingga pengguna terdorong ke mode otomatis. | **Telegram**: sinyal dengan tombol ✅ Setujui / ❌ Tolak, notifikasi eksekusi, penutupan, dan kill-switch, ringkasan harian ±07:00 WIB, serta perintah `/status /hari_ini /sinyal /jeda /lanjut`. Hanya chat ID terdaftar yang dilayani. |
| 3 | Dashboard berisi tabel teknis ("trend_score", "ADX"). | Pengguna tidak tahu apakah agen sehat, mengapa agen tidak trading, atau apa yang harus dilakukan. | **Beranda "Hari ini"** dalam bahasa awam: status agen, hasil riset, tindakan yang diperlukan, dan **apa yang ditunggu agen**, misalnya "USDCAD: tren naik — BUY bila harga TUTUP di atas 1.44811 (0,6× ATR lagi)". |
| 4 | Tidak ada jalur yang jelas dari simulasi ke uang nyata. | Pengguna berpindah ke live setelah beberapa trade untung, persis pola yang membuat 74–89% trader ritel rugi. | **Gerbang kelulusan Paper → Demo → Live** dengan kriteria terukur: lama berjalan, jumlah trade, uptime, kill-switch, konsistensi hasil dengan riset, kecukupan modal, dan konfirmasi tertulis broker untuk live. **Rapor** hasil nyata vs ekspektasi, plus estimasi waktu yang jujur. |
| 5 | Tidak ada tanda apakah proses latar belakang berjalan. | Agen bisa mati diam-diam, dan pengguna mengira "tidak ada sinyal". | Heartbeat diperbarui tiap menit. Beranda memperingatkan bila agen mati. Notifikasi Telegram bila siklus gagal 1, 3, atau 10 kali berturut-turut. Peluncur Windows otomatis restart. |
| 6 | Mengubah "modal awal simulasi" tidak berpengaruh setelah agen pernah jalan. | Pengguna bingung karena pengaturan tampak rusak. | Tombol **Reset akun simulasi** dengan konfirmasi. |
| 7 | Slider risiko bisa sampai 2%. Semua angka risiko mentah. | Mudah menyetel risiko berbahaya tanpa memahami akibatnya. | **Profil risiko**: Konservatif / Standar / Kustom, dengan slider kustom dibatasi 1%. Ringkasan aturan setiap profil ditampilkan. |
| 8 | Semua angka dalam USD. | Pengguna Indonesia harus menghitung sendiri. | Ekuitas dan modal minimum juga ditampilkan dalam Rupiah. |
| 9 | Tidak ada laporan untuk pajak. | Pencatatan SPT manual dan rawan salah. | **Ekspor CSV** trade selesai dengan kurs USD/IDR penutupan hari exit, plus ringkasan per tahun. |
| 10 | UI dan Telegram bisa mengeksekusi sinyal bersamaan dengan siklus agen. | Risiko posisi ganda bila tombol diklik dua kali. | Kunci (lock) pada siklus dan eksekusi. Eksekusi hanya untuk sinyal berstatus *pending*, jadi klik ganda aman. Sudah diuji. |
| 11 | Mode otomatis di broker nyata bisa diaktifkan tanpa syarat. | Berpotensi melanggar PADG 26/2025 Pasal 33. | Mode otomatis di broker nyata hanya bisa disimpan bila konfirmasi tertulis broker dicentang. |
| 12 | Instalasi membutuhkan pengetahuan terminal. | Hambatan besar bagi persona utama. | `scripts/windows/pasang.bat`, `mulai_ui.bat`, `mulai_agen.bat`, dengan panduan Task Scheduler. |

## 4. Fakta yang harus dikomunikasikan dengan jujur
- **Modal minimum ±Rp46–90 juta per pair** pada risiko 0,5%, karena lot minimum 0,01 dan stop ATR harian 126–269 pip. Pada profil konservatif, angkanya menjadi dua kali lipat.
- **Frekuensi trading rendah**: ±3,5 trade/tahun pada pair yang lolos riset saat ini. Mengumpulkan 10 trade sebagai bukti butuh ±3 tahun. Produk menampilkan angka ini daripada mendorong overtrading.
- **Belum ada strategi yang lolos kuat.** Agen saat ini hanya menradingkan USDCAD dengan risiko 50%.

## 5. Metrik produk
- **North star**: *hari agen berjalan sehat dengan 100% keputusan sesuai aturan*. Kami tidak memakai P/L sebagai north star, karena P/L jangka pendek sebagian besar adalah keberuntungan.
- **Metrik pendukung:**
  - uptime agen ≥ 90%;
  - persentase sinyal *pending* yang ditanggapi sebelum kedaluwarsa (target ≥ 90%, mengukur efektivitas notifikasi);
  - selisih hasil nyata vs ekspektasi riset (dalam galat baku).
- **Guardrail:** drawdown maksimum, jumlah kill-switch, dan jumlah sinyal ditolak karena modal tidak cukup. Bila yang terakhir tinggi, itu sinyal edukasi.

## 6. Alur pengguna (target)
1. **Hari 0:** pasang (`pasang.bat`) → riset pertama (tombol di Beranda) → aktifkan Telegram → jalankan `mulai_agen.bat`.
2. **Hari 1–90+:** simulasi dengan persetujuan manual. Setujui atau tolak dari HP. Baca ringkasan harian.
3. **Gerbang 1:** semua kriteria ✅ → akun demo MT5 di broker berizin. Minta konfirmasi tertulis soal bot.
4. **Gerbang 2:** lulus → live dengan profil Konservatif dan persetujuan manual.

## 7. Roadmap berikutnya (prioritas)
1. ✅ *Selesai:* **Sinkronisasi riwayat deal MT5** (profit + swap + komisi + fee, alasan penutupan) dan OANDA (realizedPL + financing). Posisi yang belum tercatat tertutup di broker tidak ditandai tertutup.
2. ✅ *Selesai:* **Dukungan akun cent** (deteksi otomatis USC, konversi ÷100, lot = kontrak/100), dengan peringatan kepatuhan bahwa akun cent umumnya offshore.
2b. ✅ *Selesai:* **Pemeriksa penyiapan MT5** (`cek-mt5` / tombol di UI):
    - koneksi dan Algo Trading;
    - jenis akun dan kesesuaian mata uang;
    - simbol per pair, termasuk deteksi akhiran otomatis;
    - lot minimum dan spread.

    Error order MT5 diterjemahkan ke bahasa Indonesia beserta tindakannya, misalnya kode 10027 → "nyalakan tombol Algo Trading".
3. **Strategi multi-aset** (varian C riset: emas, indeks) bila broker menyediakan. Diversifikasi adalah sumber perbaikan terbesar menurut riset.
4. **Installer satu-klik / aplikasi desktop** dan panduan VPS Windows untuk berjalan 24/7.
5. **Pemberitahuan rilis ulang riset** ("status USDCAD berubah dari watch ke rejected").

## 8. Keterbatasan yang diketahui
- Adapter MT5 diuji dengan **simulator MT5 tiruan** (`tests/fake_mt5.py`): ID posisi ≠ ID order, simbol berakhiran, akun cent, stop-loss di sisi broker, dan Algo Trading mati. Ini belum diuji dengan terminal MT5 sungguhan karena paket resminya hanya ada untuk Windows. Uji pertama di akun demo dengan `cek-mt5` wajib dilakukan.
- Telegram diuji dengan API tiruan. Pengiriman nyata butuh token bot pengguna.
- Data harga gratis (Yahoo) tidak dijamin. Untuk demo/live, data diambil dari broker.
