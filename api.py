"""
FastAPI wrapper — upload a medical file via HTTP and get structured data back.
Run: uvicorn api:app --reload
"""

import os, shutil, tempfile
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
import uvicorn

from medical_parser import get_db_connection, process_medical_file, SUPPORTED_TYPES

app = FastAPI(
    title="Medical File Parser API",
    description="Upload PDF / Image / DOCX medical files and extract structured data into MySQL.",
    version="1.0.0",
)

@app.on_event("startup")
def startup():
    app.state.db = get_db_connection()

@app.on_event("shutdown")
def shutdown():
    if hasattr(app.state, "db"):
        app.state.db.close()


@app.post("/parse", summary="Upload and parse a medical file")
async def parse_file(file: UploadFile = File(...)):
    ext = Path(file.filename).suffix.lower()
    if ext not in SUPPORTED_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type '{ext}'. Allowed: {list(SUPPORTED_TYPES)}",
        )

    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name

    try:
        result = process_medical_file(tmp_path, app.state.db)
        return JSONResponse({"status": "success", **result})
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        os.unlink(tmp_path)


@app.get("/records", summary="List recent medical records")
def list_records(limit: int = 20):
    cursor = app.state.db.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT mr.id, mr.patient_name, mr.document_type, mr.report_date,
               mr.doctor_name, mr.hospital_name, mf.file_name, mf.uploaded_at
        FROM   medical_records mr
        JOIN   medical_files   mf ON mf.id = mr.file_id
        ORDER  BY mr.created_at DESC
        LIMIT  %s
        """,
        (limit,),
    )
    rows = cursor.fetchall()
    cursor.close()
    return {"records": rows, "total": len(rows)}


@app.get("/records/{record_id}", summary="Get full medical record")
def get_record(record_id: int):
    cursor = app.state.db.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT mr.*, mf.file_name, mf.file_type, mf.uploaded_at
        FROM   medical_records mr
        JOIN   medical_files   mf ON mf.id = mr.file_id
        WHERE  mr.id = %s
        """,
        (record_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    if not row:
        raise HTTPException(status_code=404, detail="Record not found")
    return row


if __name__ == "__main__":
    uvicorn.run("api:app", host="0.0.0.0", port=8000, reload=True)
