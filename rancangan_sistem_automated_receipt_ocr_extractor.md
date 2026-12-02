# Dokumen Rancangan Sistem (System Design Document)
**Nama Proyek:** Automated Invoice & Receipt OCR Extractor (AI-Powered Expense Tracker)  
**Integrasi Utama:** Google AI Studio (Gemini API) & Google Sheets API (Service Account)  
**Tanggal Penyusunan:** 2 Desember 2026  

---

## 1. Latar Belakang & Tujuan Sistem

### 1.1 Latar Belakang
Pencatatan data pengeluaran operasional, kuitansi, dan struk belanja (*reimbursement*) secara manual memakan waktu dan rentan terhadap kesalahan input angka (*human error*). Format struk dari berbagai vendor dan toko ritel juga sangat bervariasi sehingga pendekatan ekstraksi teks konvensional berbasis aturan statis (*regex*) sering gagal.

### 1.2 Tujuan Proyek
1. **Otomatisasi Ekstraksi Data:** Memanfaatkan kemampuan *native multimodal* dari **Gemini API (Google AI Studio)** untuk membaca gambar struk maupun dokumen PDF secara langsung tanpa memerlukan pustaka OCR eksternal.
2. **Standarisasi Output:** Memaksa respons AI ke dalam format struktur data JSON yang baku dan tervalidasi menggunakan skema ketat (*Structured Outputs*).
3. **Integrasi Cloud Real-Time:** Mengirimkan hasil ekstraksi secara otomatis ke dalam **Google Sheets** menggunakan kredensial `service-account-key.json` dari Google Cloud Console agar data dapat langsung dipantau dan diolah oleh tim terkait.

---

## 2. Arsitektur & Alur Kerja Sistem

Sistem dirancang menggunakan arsitektur *lightweight client-to-cloud* sehingga tidak membebani spesifikasi perangkat keras lokal.

### 2.1 Diagram Alur Kerja (Pipeline)

```text
+-----------------------+       +---------------------------+       +-------------------------+
|   1. INPUT LAYER      |       |   2. AI PROCESSING LAYER  |       |   3. VALIDATION LAYER   |
| - Upload via Web UI   | ----> | - Google GenAI SDK        | ----> | - Split-Screen Preview  |
| - Folder Watcher      |       | - Model: gemini-2.5-flash |       | - Koreksi Manual Cepat  |
|   (JPG, PNG, PDF)     |       | - Pydantic JSON Schema    |       | - Duplicate Detection   |
+-----------------------+       +---------------------------+       +-------------------------+
                                                                                 |
                                                                                 v
+-----------------------+       +---------------------------+       +-------------------------+
|   5. REPORTING        |       |   4. STORAGE LAYER        |       |   AUTH & SECURITY       |
| - Auto-Summary Sheets | <---- | - Google Sheets API       | <---- | - GEMINI_API_KEY (.env) |
| - Grafik Pengeluaran  |       | - Tab: Rekap_Transaksi    |       | - service-account-key   |
| - Filter Kategori     |       | - Tab: Detail_Item        |       |   .json (GCP IAM)       |
+-----------------------+       +---------------------------+       +-------------------------+
```

### 2.2 Penjelasan Tahapan Proses
1. **Input File (Ingestion):** Pengguna mengunggah foto struk (`.jpg`, `.png`, `.webp`) atau dokumen invoice (`.pdf`) melalui antarmuka web lokal (atau menaruh file ke folder pantauan otomatis).
2. **Multimodal Analysis (Gemini API):** File dikirim langsung ke endpoint API Google AI Studio menggunakan model `gemini-2.5-flash`. Model melakukan pembacaan visual, koreksi kemiringan teks secara internal, dan klasifikasi kategori pengeluaran secara bersamaan.
3. **Schema Enforcement:** Menggunakan fitur *Structured Outputs* dengan definisi kelas `Pydantic`, sistem memastikan respons dari AI 100% berupa JSON yang valid tanpa teks narasi tambahan.
4. **Human-in-the-Loop Validation (Opsional):** Antarmuka web menampilkan gambar struk asli di sisi kiri dan formulir hasil ekstraksi di sisi kanan. Pengguna dapat melakukan penyesuaian jika ada karakter yang kurang jelas sebelum menekan tombol simpan.
5. **Spreadsheet Ingestion:** Skrip backend melakukan autentikasi menggunakan `service-account-key.json`, lalu menambahkan (*append*) baris ringkasan ke tab utama dan rincian barang ke tab kedua di Google Sheets.

---

## 3. Spesifikasi Teknologi (Tech Stack)

| Komponen | Teknologi / Library | Versi / Model | Peran dalam Sistem |
| :--- | :--- | :--- | :--- |
| **Bahasa Pemrograman** | Python | `3.10+` | Bahasa utama pemrosesan backend dan antarmuka. |
| **AI & Multimodal Engine** | `google-genai` | `gemini-2.5-flash` | Membaca gambar/PDF struk dan mengekstrak entitas menjadi JSON. |
| **Data Validation** | `pydantic` | `v2+` | Mendefinisikan kontrak skema JSON dan tipe data (integer, float, date). |
| **Google Sheets Client** | `gspread` & `google-auth` | Terbaru | Autentikasi Service Account dan operasi baca/tulis ke Google Sheets. |
| **Antarmuka Web (UI)** | `Streamlit` | Terbaru | Membangun dashboard *split-screen* interaktif dengan cepat. |
| **Folder Automation** | `watchdog` | Terbaru | *(Opsional)* Memantau folder lokal untuk pemrosesan otomatis tanpa klik. |
| **Environment Manager** | `python-dotenv` | Terbaru | Mengelola API Key dan ID Spreadsheet secara aman di luar kode sumber. |

---

## 4. Konfigurasi Kredensial & Keamanan

Sistem membutuhkan dua kredensial utama yang tidak boleh diunggah ke repositori publik (*Git*):

### 4.1 Google AI Studio (`GEMINI_API_KEY`)
1. Masuk ke [Google AI Studio](https://aistudio.google.com/).
2. Buat API Key baru pada menu **Get API key**.
3. Simpan ke dalam file `.env` pada direktori utama proyek.

### 4.2 Google Cloud Service Account (`service-account-key.json`)
1. Buka [Google Cloud Console](https://console.cloud.google.com/) dan pilih atau buat proyek baru.
2. Aktifkan dua API berikut melalui menu **APIs & Services > Library**:
   * **Google Sheets API**
   * **Google Drive API**
3. Buka menu **IAM & Admin > Service Accounts**, lalu buat *Service Account* baru (misal: `receipt-ocr-worker`).
4. Masuk ke tab **Keys** pada Service Account tersebut, klik **Add Key > Create new key > JSON**, lalu unduh file dan simpan sebagai `service-account-key.json` di folder proyek.
5. **Langkah Krusial (Izin Akses):** Buka file `service-account-key.json`, salin nilai dari atribut `"client_email"`, lalu buka file Google Spreadsheet tujuan, klik tombol **Share**, dan berikan akses **Editor** kepada alamat email Service Account tersebut.

---

## 5. Desain Struktur Data & Skema JSON

### 5.1 Skema Output JSON (Kontrak Respons Gemini API)
Berikut adalah struktur JSON yang akan dihasilkan oleh Gemini API untuk setiap struk yang diproses:

```json
{
  "merchant_name": "PT Sumber Alfaria Trijaya Tbk",
  "transaction_date": "2026-12-02",
  "receipt_number": "INV-20261202-8841",
  "category": "Konsumsi",
  "items": [
    {
      "item_name": "Kopi Susu 250ml",
      "quantity": 2,
      "unit_price": 7500,
      "total_price": 15000
    },
    {
      "item_name": "Roti Tawar Kupas",
      "quantity": 1,
      "unit_price": 16500,
      "total_price": 16500
    }
  ],
  "subtotal": 31500,
  "tax_amount": 3465,
  "discount_amount": 0,
  "grand_total": 34965,
  "payment_method": "QRIS",
  "confidence_notes": "Teks terbaca sangat jelas"
}
```

### 5.2 Daftar Kategori Otomatis
AI diinstruksikan untuk mengklasifikasikan struk ke dalam salah satu kategori standar berikut:
* `Konsumsi` (Makanan, minuman, jamuan rapat)
* `Transportasi` (BBM, parkir, tol, ojek/taksi online)
* `ATK & Perlengkapan` (Kertas, tinta, alat tulis kantor)
* `Operasional & Utilitas` (Pulsa, paket data, kurir/ekspedisi)
* `Lain-lain` (Pengeluaran di luar kategori di atas)

---

## 6. Desain Struktur Google Spreadsheet

Buat satu file Google Spreadsheet (misalnya bernama **`Laporan_Pengeluaran_OCR_2026`**) dengan **3 buah tab (worksheet)**:

### Tab 1: `Rekap_Transaksi` (Master Data)
Menyimpan satu baris ringkasan untuk setiap dokumen/struk yang masuk.

| Kolom | Nama Header | Tipe Data | Keterangan |
| :--- | :--- | :--- | :--- |
| **A** | `Timestamp_Input` | Datetime | Waktu sistem memproses struk (`YYYY-MM-DD HH:MM:SS`) |
| **B** | `ID_Transaksi` | String | Hash unik (`MD5` dari toko + tanggal + total) untuk cegah duplikat |
| **C** | `Tanggal_Struk` | Date | Tanggal transaksi yang tertera pada struk (`YYYY-MM-DD`) |
| **D** | `Nama_Merchant` | String | Nama toko, restoran, atau penyedia jasa |
| **E** | `No_Referensi` | String | Nomor struk / nomor invoice (jika ada) |
| **F** | `Kategori` | String | Hasil klasifikasi otomatis dari AI |
| **G** | `Subtotal` | Currency/Int | Total harga sebelum pajak dan diskon |
| **H** | `Pajak_PPN` | Currency/Int | Nominal pajak (PPN / PB1) |
| **I** | `Diskon` | Currency/Int | Nominal potongan harga |
| **J** | `Total_Bayar` | Currency/Int | Nominal akhir yang dibayarkan |
| **K** | `Metode_Bayar` | String | Tunai, QRIS, Debit, Kartu Kredit, atau Transfer |
| **L** | `Status_Validasi` | String | `Auto-Verified` atau `Edited by User` |

### Tab 2: `Detail_Item` (Rincian Barang)
Menyimpan daftar item per baris yang terhubung dengan Tab 1 melalui kolom `ID_Transaksi`.

| Kolom | Nama Header | Tipe Data | Keterangan |
| :--- | :--- | :--- | :--- |
| **A** | `ID_Transaksi` | String | Foreign key yang merujuk ke Tab `Rekap_Transaksi` |
| **B** | `Tanggal_Struk` | Date | Tanggal transaksi |
| **C** | `Nama_Merchant` | String | Nama toko tempat pembelian |
| **D** | `Nama_Barang` | String | Nama item yang tertera di struk |
| **E** | `Qty` | Integer/Float | Jumlah barang yang dibeli |
| **F** | `Harga_Satuan` | Currency/Int | Harga per unit barang |
| **G** | `Total_Harga_Item` | Currency/Int | Perkalian `Qty * Harga_Satuan` |

### Tab 3: `Dashboard_Ringkasan` (Rumus Otomatis Sheets)
Tab ini tidak ditulis oleh Python, melainkan menggunakan rumus bawaan Google Sheets (`SUMIF`, `COUNTIF`, `QUERY`) untuk menampilkan:
* Total pengeluaran bulan berjalan.
* Rekap pengeluaran per kategori beserta grafik lingkaran (*Pie Chart*).
* Tren pengeluaran harian beserta grafik batang (*Bar Chart*).

---

## 7. Struktur Direktori Proyek

Struktur folder proyek dirancang modular agar mudah dikembangkan dan dipelihara:

```text
receipt-ocr-sheets/
├── .env                        # Menyimpan GEMINI_API_KEY dan SPREADSHEET_ID
├── .gitignore                  # Mengabaikan .env, service-account-key.json, dan venv/
├── service-account-key.json    # File kredensial dari Google Cloud Console
├── requirements.txt            # Daftar pustaka Python (google-genai, gspread, pydantic, streamlit)
├── app.py                      # Aplikasi utama antarmuka web (Streamlit Split-Screen UI)
├── watcher.py                  # Skrip opsional untuk pemantauan folder otomatis
├── core/
│   ├── __init__.py
│   ├── schemas.py              # Definisi model Pydantic untuk Structured Output Gemini
│   ├── gemini_extractor.py     # Logika pemanggilan API Google AI Studio
│   └── sheets_manager.py       # Logika autentikasi Service Account & append ke Google Sheets
└── watch_folder/               # Folder input jika menggunakan mode otomatisasi folder
    ├── processed/              # Folder arsip struk yang sudah berhasil masuk ke Sheets
    └── failed/                 # Folder arsip struk yang gagal diproses
```

---

## 8. Penanganan Error & Edge Cases

1. **Deteksi Struk Duplikat (*Duplicate Prevention*):**
   * Sebelum melakukan *append* ke Google Sheets, sistem membuat signature unik berupa `hash = md5(f"{merchant_name}_{transaction_date}_{grand_total}")`.
   * Sistem memeriksa kolom `ID_Transaksi` pada tab `Rekap_Transaksi`. Jika hash sudah ada, sistem akan menampilkan peringatan *"Struk ini terindikasi sudah pernah diinput sebelumnya"* dan meminta konfirmasi pengguna.
2. **Validasi Matematis Internal:**
   * Backend melakukan pengecekan silang sederhana: apakah `Subtotal + Pajak - Diskon ≈ Total_Bayar`. Jika terdapat selisih (misalnya akibat teks struk yang terlipat/buram), sistem memberi tanda kuning (*Warning*) pada UI agar pengguna memeriksa ulang angka tersebut sebelum disimpan.
3. **API Rate Limit & Retry Mechanism:**
   * Menggunakan mekanisme *exponential backoff* (jeda ulang otomatis jika terjadi gangguan jaringan sementara saat menghubungi server Google AI Studio atau Google Sheets API).

---

## 9. Roadmap Pengembangan Bertahap

* **Fase 1 (MVP - Core Pipeline):** Membangun modul `schemas.py`, `gemini_extractor.py`, dan `sheets_manager.py` berbasis CLI untuk memastikan gambar struk berhasil terbaca dan masuk ke Google Sheets.
* **Fase 2 (Interactive Web UI):** Membangun `app.py` menggunakan Streamlit dengan tata letak *split-screen* (preview gambar struk di kiri, form edit data di kanan) serta log status *real-time*.
* **Fase 3 (Auto-Folder Watcher):** Menambahkan `watcher.py` agar pengguna cukup memindahkan banyak file foto struk sekaligus ke satu folder untuk diproses secara *batch* di latar belakang.
* **Fase 4 (Analytics Dashboard):** Melengkapi tab `Dashboard_Ringkasan` di Google Sheets dengan grafik visual dan rekap bulanan otomatis.