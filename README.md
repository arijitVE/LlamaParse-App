# Medical File Parser — LlamaParse + Claude + MySQL

Parses medical files (PDF, images, DOCX, TXT), extracts structured clinical
data using LlamaParse + Claude, and saves everything to MySQL.

---

## Architecture

```
Medical File (PDF / Image / DOCX / TXT)
        │
        ▼
  ┌─────────────┐      LlamaParse Cloud
  │  Extractor  │ ──▶  (OCR + Layout-aware parsing)
  └─────────────┘
        │ raw markdown text
        ▼
  ┌─────────────┐      Claude claude-sonnet-4-6
  │ Structurer  │ ──▶  (JSON extraction)
  └─────────────┘
        │ structured dict
        ▼
  ┌─────────────┐
  │   MySQL DB  │ ──▶  medical_files + medical_records tables
  └─────────────┘
```

---

## Setup

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure environment
```bash
cp .env.example .env
# Fill in your API keys and DB credentials
```

### 3. MySQL
Make sure MySQL is running. The script auto-creates the database and tables.

---

## Usage

### CLI — single file
```bash
python medical_parser.py /path/to/report.pdf --pretty
```

### CLI — whole directory
```bash
python medical_parser.py /path/to/medical_docs/ --pretty
```

### REST API
```bash
uvicorn api:app --reload
# Then open http://localhost:8000/docs
```

Upload via curl:
```bash
curl -X POST http://localhost:8000/parse \
     -F "file=@/path/to/lab_report.pdf"
```

---

## Supported File Types

| Extension | Parser Used |
|-----------|-------------|
| `.pdf`    | LlamaParse (text + OCR) |
| `.png` `.jpg` `.jpeg` `.tiff` `.bmp` | LlamaParse (vision OCR) |
| `.docx`   | LlamaParse |
| `.txt`    | Direct read |

---

## MySQL Schema

### `medical_files`
| Column | Type | Description |
|--------|------|-------------|
| id | INT | Primary key |
| file_name | VARCHAR | Original filename |
| file_type | VARCHAR | pdf / png / jpg / docx |
| file_hash | VARCHAR(64) | SHA-256 for dedup |
| raw_text | LONGTEXT | Raw extracted markdown |
| uploaded_at | DATETIME | Timestamp |

### `medical_records`
| Column | Type | Description |
|--------|------|-------------|
| id | INT | Primary key |
| file_id | INT | FK → medical_files |
| patient_name | VARCHAR | Patient full name |
| patient_dob | DATE | Date of birth |
| patient_gender | VARCHAR | Male / Female / Other |
| patient_id | VARCHAR | Hospital / MRN ID |
| blood_type | VARCHAR | A+ / B- / O+ etc |
| diagnosis | TEXT | Diagnosis summary |
| medications | JSON | `[{name, dosage, frequency}]` |
| allergies | JSON | List of allergens |
| lab_results | JSON | `[{test, value, unit, status}]` |
| vital_signs | JSON | `{bp, hr, temp, spo2, ...}` |
| doctor_name | VARCHAR | Attending physician |
| hospital_name | VARCHAR | Facility name |
| report_date | DATE | Date on the document |
| document_type | VARCHAR | lab_report / prescription / etc |
| additional_info | JSON | Catch-all for extra data |
| created_at | DATETIME | Insert timestamp |

---

## Environment Variables

| Variable | Description |
|----------|-------------|
| `LLAMA_CLOUD_API_KEY` | LlamaParse API key (https://cloud.llamaindex.ai) |
| `ANTHROPIC_API_KEY` | Anthropic API key |
| `MYSQL_HOST` | DB host (default: localhost) |
| `MYSQL_PORT` | DB port (default: 3306) |
| `MYSQL_USER` | DB user (default: root) |
| `MYSQL_PASSWORD` | DB password |
| `MYSQL_DATABASE` | DB name (default: medical_records) |
