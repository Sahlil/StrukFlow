# Automated Invoice & Receipt OCR Extractor

Sistem pencatatan pengeluaran otomatis berbasis **Gemini API (`gemini-2.5-flash`)** dengan *Structured Outputs* (`Pydantic`), antarmuka web *split-screen* (**Streamlit**), pemantauan folder **Google Drive**, dan integrasi **Google Sheets** via Service Account.

## Struktur Proyek

```text
.
├── .env.example                # Template variabel lingkungan
├── .gitignore
├── requirements.txt
├── cli.py                      # Mode CLI (Fase 1 MVP)
├── app.py                      # Aplikasi Web Split-Screen Streamlit (Fase 2)
├── watcher.py                  # Google Drive watcher untuk pemrosesan batch (Fase 3)
├── core/
│   ├── __init__.py
│   ├── utils.py                # Retry exponential backoff, MIME helper, env loader
│   ├── schemas.py              # Model Pydantic, hash MD5 ID_Transaksi, validasi matematis
│   ├── gemini_extractor.py     # Ekstraksi multimodal Gemini 2.5 Flash
│   ├── drive_manager.py       # Membaca, mengunduh, dan mengarsipkan struk di Google Drive
│   └── sheets_manager.py       # Integrasi Google Sheets (Rekap_Transaksi, Detail_Item, Dashboard_Ringkasan)
├── tests/                      # Unit test terautomasi
```

## Persiapan & Instalasi

1. Buat dan aktifkan virtual environment Python 3.10+:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Salin `.env.example` menjadi `.env`, lalu isi kredensial Anda:
   ```bash
   cp .env.example .env
   ```
   - `GEMINI_API_KEY`: API key dari [Google AI Studio](https://aistudio.google.com/).
   - `SPREADSHEET_ID`: ID dari URL Google Spreadsheet tujuan.
   - `DRIVE_FOLDER_ID`: ID folder Google Drive untuk menerima struk. ID ada di URL folder setelah `/folders/`.

3. Simpan file kredensial Service Account Google Cloud sebagai `service-account-key.json` di direktori proyek, dan pastikan email `client_email` di dalamnya diberi akses **Editor** pada Google Spreadsheet serta folder Google Drive tujuan. API Google Drive harus diaktifkan pada project Google Cloud yang sama.

## Cara Menjalankan

### 1. Inisialisasi Tab Google Sheets
```bash
python cli.py --setup-sheets
```
Perintah ini memastikan 3 tab tersedia:
- `Rekap_Transaksi` (Master Data kolom A–L)
- `Detail_Item` (Rincian Barang kolom A–G)
- `Dashboard_Ringkasan` (Rumus otomatis `COUNTA`, `SUM`, `SUMIFS`, `COUNTIF`, `SUMIF`, dan `QUERY`)

### 2. Mode CLI (Uji Cepat / Dry Run)
```bash
python cli.py path/to/struk.jpg --dry-run
python cli.py path/to/struk.jpg
```

### 3. Antarmuka Web Split-Screen (Streamlit)
```bash
streamlit run app.py
```

### 4. Google Drive Watcher
Unggah foto/PDF struk langsung ke folder Google Drive yang ID-nya diatur melalui `DRIVE_FOLDER_ID`. Watcher memeriksa folder secara berkala dan otomatis membuat subfolder `processed` serta `failed` untuk mengarsipkan hasilnya:
```bash
python watcher.py
# Atur interval pemeriksaan (dalam detik):
python watcher.py --poll-interval 30
# Proses file yang ada saat ini saja lalu keluar:
python watcher.py --once
```
