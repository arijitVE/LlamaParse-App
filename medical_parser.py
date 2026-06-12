"""
Medical File Parser — LlamaParse + MySQL
Supports: PDF, PNG, JPG, JPEG, TIFF, BMP, DOCX, TXT
Extracts structured medical data and saves to MySQL.
"""

import os
import json
import asyncio
import logging
import hashlib
import mimetypes
from pathlib import Path
from datetime import datetime
from typing import Optional

import nest_asyncio
nest_asyncio.apply()

# ── third-party ──────────────────────────────────────────────────────────────
import mysql.connector
from mysql.connector import Error as MySQLError
from llama_parse import LlamaParse
import anthropic

# ── config ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

LLAMA_API_KEY   = os.getenv("LLAMA_CLOUD_API_KEY", "")
ANTHROPIC_KEY   = os.getenv("ANTHROPIC_API_KEY", "")

DB_CONFIG = {
    "host":     os.getenv("MYSQL_HOST", "localhost"),
    "port":     int(os.getenv("MYSQL_PORT", 3306)),
    "user":     os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", ""),
    "database": os.getenv("MYSQL_DATABASE", "medical_records"),
}

SUPPORTED_TYPES = {
    ".pdf":  "application/pdf",
    ".png":  "image/png",
    ".jpg":  "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tiff": "image/tiff",
    ".tif":  "image/tiff",
    ".bmp":  "image/bmp",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt":  "text/plain",
}

# ── DB layer ─────────────────────────────────────────────────────────────────
DDL = """
CREATE TABLE IF NOT EXISTS medical_files (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    file_name       VARCHAR(255)    NOT NULL,
    file_type       VARCHAR(50)     NOT NULL,
    file_hash       VARCHAR(64)     UNIQUE,
    raw_text        LONGTEXT,
    uploaded_at     DATETIME        DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS medical_records (
    id                  INT AUTO_INCREMENT PRIMARY KEY,
    file_id             INT NOT NULL,
    patient_name        VARCHAR(255),
    patient_dob         DATE,
    patient_gender      VARCHAR(20),
    patient_id          VARCHAR(100),
    blood_type          VARCHAR(10),
    diagnosis           TEXT,
    medications         JSON,
    allergies           JSON,
    lab_results         JSON,
    vital_signs         JSON,
    doctor_name         VARCHAR(255),
    hospital_name       VARCHAR(255),
    report_date         DATE,
    document_type       VARCHAR(100)    COMMENT 'lab_report | prescription | discharge_summary | radiology | general',
    additional_info     JSON,
    created_at          DATETIME        DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (file_id) REFERENCES medical_files(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

def get_db_connection():
    """Open a MySQL connection, auto-creating the database if absent."""
    try:
        # Connect without specifying DB first so we can CREATE it
        cfg_no_db = {k: v for k, v in DB_CONFIG.items() if k != "database"}
        conn = mysql.connector.connect(**cfg_no_db)
        cursor = conn.cursor()
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{DB_CONFIG['database']}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        cursor.close()
        conn.close()

        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()
        for stmt in DDL.strip().split(";"):
            stmt = stmt.strip()
            if stmt:
                cursor.execute(stmt)
        conn.commit()
        cursor.close()
        log.info("MySQL connection OK — database '%s'", DB_CONFIG["database"])
        return conn
    except MySQLError as exc:
        log.error("MySQL connection failed: %s", exc)
        raise


def save_file_record(conn, file_name: str, file_type: str, file_hash: str, raw_text: str) -> int:
    cursor = conn.cursor()
    sql = """
        INSERT INTO medical_files (file_name, file_type, file_hash, raw_text)
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE raw_text = VALUES(raw_text), file_name = VALUES(file_name)
    """
    cursor.execute(sql, (file_name, file_type, file_hash, raw_text))
    conn.commit()
    file_id = cursor.lastrowid or _get_file_id_by_hash(conn, file_hash)
    cursor.close()
    return file_id


def _get_file_id_by_hash(conn, file_hash: str) -> int:
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM medical_files WHERE file_hash = %s", (file_hash,))
    row = cursor.fetchone()
    cursor.close()
    return row[0] if row else None


def save_medical_record(conn, file_id: int, data: dict) -> int:
    cursor = conn.cursor()

    def _date(val):
        if not val:
            return None
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"):
            try:
                return datetime.strptime(str(val), fmt).date()
            except ValueError:
                continue
        return None

    def _json(val):
        if val is None:
            return None
        if isinstance(val, (dict, list)):
            return json.dumps(val)
        return json.dumps({"value": str(val)})

    sql = """
        INSERT INTO medical_records (
            file_id, patient_name, patient_dob, patient_gender, patient_id,
            blood_type, diagnosis, medications, allergies, lab_results,
            vital_signs, doctor_name, hospital_name, report_date,
            document_type, additional_info
        ) VALUES (
            %s,%s,%s,%s,%s,
            %s,%s,%s,%s,%s,
            %s,%s,%s,%s,
            %s,%s
        )
    """
    values = (
        file_id,
        data.get("patient_name"),
        _date(data.get("patient_dob")),
        data.get("patient_gender"),
        data.get("patient_id"),
        data.get("blood_type"),
        data.get("diagnosis"),
        _json(data.get("medications")),
        _json(data.get("allergies")),
        _json(data.get("lab_results")),
        _json(data.get("vital_signs")),
        data.get("doctor_name"),
        data.get("hospital_name"),
        _date(data.get("report_date")),
        data.get("document_type", "general"),
        _json(data.get("additional_info")),
    )
    cursor.execute(sql, values)
    conn.commit()
    record_id = cursor.lastrowid
    cursor.close()
    return record_id


# ── parsing ──────────────────────────────────────────────────────────────────

def file_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_with_llama(file_path: str, file_ext: str) -> str:
    """Use LlamaParse to extract raw text from any supported file."""
    if not LLAMA_API_KEY:
        raise EnvironmentError("LLAMA_CLOUD_API_KEY not set")

    parser = LlamaParse(
        api_key=LLAMA_API_KEY,
        result_type="markdown",
        verbose=False,
        language="en",
        # OCR-grade parsing for images / scanned PDFs
        parsing_instruction=(
            "This is a medical document. Extract ALL text including tables, "
            "lab values, patient demographics, medication lists, diagnoses, "
            "vital signs, and any other clinical information. Preserve structure."
        ),
    )

    documents = parser.load_data(file_path)
    return "\n\n".join(doc.text for doc in documents if doc.text)


def extract_txt(file_path: str) -> str:
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def extract_text(file_path: str) -> str:
    """Route file to the right extractor."""
    ext = Path(file_path).suffix.lower()
    log.info("Extracting text from %s (type: %s)", Path(file_path).name, ext)

    if ext == ".txt":
        return extract_txt(file_path)
    elif ext in SUPPORTED_TYPES:
        return extract_with_llama(file_path, ext)
    else:
        raise ValueError(f"Unsupported file type: {ext}. Supported: {list(SUPPORTED_TYPES)}")


# ── AI structuring ────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a medical data extraction AI. Given raw text from a medical document, extract structured data and return ONLY a valid JSON object with these fields (use null for missing values):

{
  "patient_name": "string or null",
  "patient_dob": "YYYY-MM-DD or null",
  "patient_gender": "Male/Female/Other or null",
  "patient_id": "string or null",
  "blood_type": "A+/A-/B+/B-/AB+/AB-/O+/O- or null",
  "diagnosis": "string summary of all diagnoses or null",
  "medications": [{"name": "...", "dosage": "...", "frequency": "..."}] or null,
  "allergies": ["allergy1", "allergy2"] or null,
  "lab_results": [{"test": "...", "value": "...", "unit": "...", "normal_range": "...", "status": "normal/abnormal"}] or null,
  "vital_signs": {"bp": "...", "heart_rate": "...", "temperature": "...", "spo2": "...", "weight": "...", "height": "..."} or null,
  "doctor_name": "string or null",
  "hospital_name": "string or null",
  "report_date": "YYYY-MM-DD or null",
  "document_type": "lab_report | prescription | discharge_summary | radiology | consultation | general",
  "additional_info": {} for any other relevant clinical data
}

Return ONLY the JSON object. No explanations, no markdown fences."""


def structure_with_claude(raw_text: str) -> dict:
    """Use Claude to turn raw extracted text into structured medical data."""
    if not ANTHROPIC_KEY:
        raise EnvironmentError("ANTHROPIC_API_KEY not set")

    client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": f"Extract medical data from this document:\n\n{raw_text[:15000]}"}],
    )

    raw_json = message.content[0].text.strip()
    # Strip markdown fences if present
    if raw_json.startswith("```"):
        raw_json = raw_json.split("```")[1]
        if raw_json.startswith("json"):
            raw_json = raw_json[4:]
    return json.loads(raw_json.strip())


# ── orchestrator ──────────────────────────────────────────────────────────────

def process_medical_file(file_path: str, db_conn) -> dict:
    """Full pipeline: extract → structure → persist → return summary."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    ext = path.suffix.lower()
    if ext not in SUPPORTED_TYPES:
        raise ValueError(f"Unsupported file type '{ext}'. Supported: {list(SUPPORTED_TYPES)}")

    log.info("━━ Processing: %s", path.name)

    # 1. Hash (dedup guard)
    fhash = file_hash(file_path)
    log.info("SHA-256: %s", fhash[:16] + "…")

    # 2. Extract raw text
    raw_text = extract_text(file_path)
    log.info("Extracted %d characters", len(raw_text))
    if not raw_text.strip():
        raise ValueError("No text could be extracted from the file")

    # 3. Save raw file record
    file_id = save_file_record(db_conn, path.name, ext.lstrip("."), fhash, raw_text)
    log.info("Saved file record — ID %s", file_id)

    # 4. Structure with Claude
    log.info("Structuring data with Claude…")
    structured = structure_with_claude(raw_text)

    # 5. Save medical record
    record_id = save_medical_record(db_conn, file_id, structured)
    log.info("Saved medical record — ID %s", record_id)

    return {
        "file_id": file_id,
        "record_id": record_id,
        "file_name": path.name,
        "document_type": structured.get("document_type"),
        "patient_name": structured.get("patient_name"),
        "extracted_fields": {k: v for k, v in structured.items() if v is not None},
    }


def process_directory(dir_path: str, db_conn) -> list[dict]:
    """Batch-process every supported file in a directory."""
    results = []
    for fp in Path(dir_path).iterdir():
        if fp.suffix.lower() in SUPPORTED_TYPES:
            try:
                result = process_medical_file(str(fp), db_conn)
                results.append({"status": "success", **result})
            except Exception as exc:
                log.error("Failed %s: %s", fp.name, exc)
                results.append({"status": "error", "file_name": fp.name, "error": str(exc)})
    return results


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse, sys

    parser = argparse.ArgumentParser(
        description="Medical File Parser — LlamaParse + Claude + MySQL"
    )
    parser.add_argument("input", help="Path to a medical file or a directory of files")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print the result JSON")
    args = parser.parse_args()

    # Validate env
    missing = [k for k in ("LLAMA_CLOUD_API_KEY", "ANTHROPIC_API_KEY") if not os.getenv(k)]
    if missing:
        log.error("Missing environment variables: %s", ", ".join(missing))
        sys.exit(1)

    conn = get_db_connection()

    try:
        target = Path(args.input)
        if target.is_dir():
            results = process_directory(str(target), conn)
        else:
            result = process_medical_file(str(target), conn)
            results = [{"status": "success", **result}]

        indent = 2 if args.pretty else None
        print(json.dumps(results, indent=indent, default=str))

    except Exception as exc:
        log.error("Fatal: %s", exc)
        sys.exit(1)
    finally:
        conn.close()
