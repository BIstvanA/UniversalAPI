from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import math
import os
import secrets
import tempfile
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, time
from pathlib import Path
from threading import RLock
from typing import Any, Literal
from zipfile import BadZipFile, ZipFile

import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, Query, Security, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, Field
from fastapi.security import APIKeyHeader, APIKeyQuery
from starlette import status

ROOT = Path(__file__).resolve().parent
STORAGE_DIR = Path(os.getenv("STORAGE_DIR", ROOT / "storage"))
ORIGINALS_DIR = STORAGE_DIR / "originals"
PROCESSED_DIR = STORAGE_DIR / "processed"
INCOMING_DIR = Path(os.getenv("INCOMING_DIR", ROOT / "incoming"))
KEY_FILE = Path(os.getenv("API_KEYS_FILE", ROOT / "keys" / "api_keys.json"))
KEY_BACKUP_FILE = Path(os.getenv("API_KEYS_BACKUP_FILE", ROOT.parent / f".{ROOT.name}-private" / "api_keys_backup.json"))
CATALOG_FILE = STORAGE_DIR / "catalog.json"
POLL_SECONDS = float(os.getenv("FILE_POLL_SECONDS", "5"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))
MAX_ROWS = int(os.getenv("MAX_ROWS_PER_DATASET", "200000"))
MAX_TEXT_CHARS = int(os.getenv("MAX_EXTRACTED_TEXT_CHARS", "2000000"))
logger = logging.getLogger("universal_data_api")
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
api_key_query = APIKeyQuery(name="key", auto_error=False)
catalog_lock = RLock()
key_lock = RLock()
catalog: dict[str, dict[str, Any]] = {}
seen_files: dict[str, tuple[int, int]] = {}

TABULAR_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".json", ".jsonl", ".ndjson", ".parquet"}
DOCUMENT_EXTENSIONS = {".txt", ".md", ".html", ".htm", ".pdf", ".docx"}
SUPPORTED_EXTENSIONS = TABULAR_EXTENSIONS | DOCUMENT_EXTENSIONS


def json_default(value: Any):
    if isinstance(value, (datetime, date, time, pd.Timestamp)):
        return value.isoformat()
    if hasattr(value, "item"):
        return value.item()
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, mode)
        os.replace(temp_name, path)
    except Exception:
        with suppress(FileNotFoundError):
            os.unlink(temp_name)
        raise


def key_records() -> list[dict[str, Any]]:
    try:
        payload = json.loads(KEY_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as exc:
        logger.exception("API key store unavailable")
        raise HTTPException(503, "API key service temporarily unavailable") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
        raise HTTPException(503, "API key store has invalid format")
    return payload["keys"]


def save_key_records(records: list[dict[str, Any]]) -> None:
    # Keep recoverable plaintext secrets in a separate, protected backup file.
    clean_records = [{k: v for k, v in item.items() if k != "api_key"} for item in records]
    atomic_write(KEY_FILE, json.dumps({"keys": clean_records}, ensure_ascii=False, indent=2))


def key_backup() -> dict[str, str]:
    try:
        payload = json.loads(KEY_BACKUP_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        payload = {"keys": {}}
    except (OSError, json.JSONDecodeError) as exc:
        logger.exception("API key backup unavailable")
        raise HTTPException(503, "API key backup is unavailable or malformed") from exc
    keys = payload.get("keys", {}) if isinstance(payload, dict) else None
    if not isinstance(keys, dict):
        raise HTTPException(503, "API key backup has invalid format")
    return {str(k): str(v) for k, v in keys.items() if isinstance(v, str)}


def save_key_backup(keys: dict[str, str]) -> None:
    atomic_write(KEY_BACKUP_FILE, json.dumps({"keys": keys}, ensure_ascii=False, indent=2))


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scope: Literal["read", "admin"] = "read"
    dataset_ids: list[str] = Field(default_factory=list, max_length=1000)


class DatasetAssignmentRequest(BaseModel):
    dataset_ids: list[str] = Field(default_factory=list, max_length=1000)


def require_scope(required: Literal["read", "admin"]):
    def dependency(
        header_key: str | None = Security(api_key_header),
        query_key: str | None = Security(api_key_query),
    ) -> dict[str, Any]:
        raw_key = header_key or query_key
        if not raw_key:
            raise HTTPException(401, "Missing API key in X-API-Key header or ?key= query parameter")
        digest = hashlib.sha256(raw_key.encode()).hexdigest()
        for item in key_records():
            stored = item.get("sha256")
            if isinstance(stored, str) and secrets.compare_digest(stored, digest) and item.get("enabled") is True:
                scopes = item.get("scopes", ["read"])
                # Treat the key store as untrusted input. In particular, do not
                # allow string membership (for example, "admin" in "superadmin")
                # or malformed scope values to grant permissions.
                if (
                    not isinstance(scopes, list)
                    or not all(scope in ("read", "admin") for scope in scopes)
                ):
                    raise HTTPException(401, "Invalid API key scope configuration")
                if required not in scopes and "admin" not in scopes:
                    raise HTTPException(403, f"API key requires '{required}' scope")
                dataset_ids = item.get("dataset_ids", [])
                if not isinstance(dataset_ids, list):
                    dataset_ids = []
                return {
                    "id": str(item.get("id", "")),
                    "name": str(item.get("name", "API client")),
                    "scopes": scopes,
                    "dataset_ids": [value for value in dataset_ids if isinstance(value, str)],
                }
        raise HTTPException(401, "Invalid or revoked API key")
    return dependency


def ensure_dataset_access(dataset_id: str, principal: dict[str, Any]) -> None:
    if dataset_id not in catalog:
        raise HTTPException(404, "Dataset not found")
    if "admin" not in principal.get("scopes", []) and dataset_id not in principal.get("dataset_ids", []):
        # Return the same response for unknown and unassigned datasets.
        raise HTTPException(404, "Dataset not found")


def json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime, date, time, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def frame_to_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    if len(frame) > MAX_ROWS:
        raise ValueError(f"File exceeds the {MAX_ROWS} row limit")
    frame = frame.copy()
    # Make duplicate/blank headers stable and unique without changing source values.
    columns: list[str] = []
    used: dict[str, int] = {}
    for index, col in enumerate(frame.columns):
        name = str(col).strip() or f"column_{index + 1}"
        used[name] = used.get(name, 0) + 1
        columns.append(name if used[name] == 1 else f"{name}_{used[name]}")
    frame.columns = columns
    return [{str(k): json_safe(v) for k, v in row.items()} for row in frame.to_dict(orient="records")]


def inspect_file(path: Path, original_name: str) -> dict[str, Any]:
    """Parse common tabular and text formats; each workbook sheet is retained separately."""
    ext = Path(original_name).suffix.casefold()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '{ext or '(no extension)'}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")

    result: dict[str, Any] = {
        "kind": "tabular" if ext in TABULAR_EXTENSIONS else "document",
        "format": ext.lstrip("."),
        "tables": {},
        "text": None,
        "metadata": {},
    }

    if ext in {".csv", ".tsv"}:
        last_error = None
        for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                sep = "\t" if ext == ".tsv" else None
                frame = pd.read_csv(path, sep=sep, engine="python", encoding=encoding)
                result["tables"]["data"] = frame_to_records(frame)
                result["metadata"]["columns"] = list(frame.columns.astype(str))
                break
            except UnicodeDecodeError as exc:
                last_error = exc
        else:
            raise ValueError(f"Could not decode text file: {last_error}")
    elif ext in {".xlsx", ".xls", ".xlsm"}:
        if ext in {".xlsx", ".xlsm"}:
            try:
                with ZipFile(path) as archive:
                    names = set(archive.namelist())
                    if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                        raise ValueError("Invalid Excel workbook container")
            except (BadZipFile, OSError) as exc:
                raise ValueError("Invalid Excel workbook") from exc
        sheets = pd.read_excel(path, sheet_name=None)
        if not sheets:
            raise ValueError("Workbook contains no worksheets")
        for sheet_name, frame in sheets.items():
            result["tables"][str(sheet_name)] = frame_to_records(frame)
        result["metadata"]["sheets"] = {
            str(name): {"rows": len(frame), "columns": list(frame.columns.astype(str))}
            for name, frame in sheets.items()
        }
    elif ext in {".json", ".jsonl", ".ndjson"}:
        raw = path.read_text(encoding="utf-8-sig")
        if ext in {".jsonl", ".ndjson"}:
            items = [json.loads(line) for line in raw.splitlines() if line.strip()]
            if len(items) > MAX_ROWS:
                raise ValueError(f"File exceeds the {MAX_ROWS} row limit")
            if items and all(isinstance(item, dict) for item in items):
                result["tables"]["data"] = [{str(k): json_safe(v) for k, v in item.items()} for item in items]
            else:
                result["tables"]["data"] = [{"value": json_safe(item)} for item in items]
        else:
            payload = json.loads(raw)
            if isinstance(payload, list):
                if len(payload) > MAX_ROWS:
                    raise ValueError(f"File exceeds the {MAX_ROWS} row limit")
                if payload and all(isinstance(item, dict) for item in payload):
                    result["tables"]["data"] = [{str(k): json_safe(v) for k, v in item.items()} for item in payload]
                else:
                    result["tables"]["data"] = [{"value": json_safe(item)} for item in payload]
            elif isinstance(payload, dict):
                # Object properties become records where possible; otherwise one record.
                result["tables"]["data"] = [json_safe(payload)]
            else:
                result["tables"]["data"] = [{"value": json_safe(payload)}]
    elif ext == ".parquet":
        frame = pd.read_parquet(path)
        result["tables"]["data"] = frame_to_records(frame)
        result["metadata"]["columns"] = list(frame.columns.astype(str))
    else:
        if ext in {".txt", ".md"}:
            extracted = path.read_text(encoding="utf-8-sig", errors="replace")
        elif ext in {".html", ".htm"}:
            from bs4 import BeautifulSoup
            extracted = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "html.parser").get_text(" ", strip=True)
        elif ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
            result["metadata"]["pages"] = len(reader.pages)
        elif ext == ".docx":
            from docx import Document
            document = Document(str(path))
            extracted = "\n".join(paragraph.text for paragraph in document.paragraphs)
            result["metadata"]["paragraphs"] = len(document.paragraphs)
        else:
            extracted = ""
        if len(extracted) > MAX_TEXT_CHARS:
            raise ValueError(f"Extracted text exceeds {MAX_TEXT_CHARS} characters")
        result["text"] = extracted
        result["metadata"]["characters"] = len(extracted)
    return result


def load_catalog() -> None:
    global catalog
    if CATALOG_FILE.exists():
        payload = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError("Catalog must be a JSON object")
        catalog = payload
    else:
        catalog = {}


def save_catalog() -> None:
    atomic_write(CATALOG_FILE, json.dumps(catalog, ensure_ascii=False, indent=2, allow_nan=False, default=json_default))


def store_dataset(source: Path, original_name: str, content_type: str | None = None) -> dict[str, Any]:
    """Create or replace a dataset by case-insensitive uploaded basename."""
    filename = Path(original_name).name
    ext = Path(filename).suffix.casefold()
    safe_ext = ext if ext in SUPPORTED_EXTENSIONS else ".bin"
    ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    with catalog_lock:
        matching_datasets = [
            (dataset_id, item) for dataset_id, item in catalog.items()
            if str(item.get("filename", "")).casefold() == filename.casefold()
        ]
        # Prefer the newest matching catalog entry if older duplicate uploads
        # already exist, matching the catalog's visible newest-first ordering.
        existing_id = (
            max(matching_datasets, key=lambda match: str(match[1].get("uploaded_at", "")))[0]
            if matching_datasets else None
        )
        dataset_id = existing_id or uuid.uuid4().hex
        original_path = ORIGINALS_DIR / f"{dataset_id}{safe_ext}"
        processed_path = PROCESSED_DIR / f"{dataset_id}.json"
        staged_original = ORIGINALS_DIR / f".{dataset_id}.{uuid.uuid4().hex}.tmp"
        staged_processed = PROCESSED_DIR / f".{dataset_id}.{uuid.uuid4().hex}.tmp"
        old_entry = catalog.get(dataset_id)

        try:
            shutil_copy(source, staged_original)
            parsed = inspect_file(staged_original, filename)
            processed = json.dumps(parsed, ensure_ascii=False, indent=2, allow_nan=False, default=json_default)
            atomic_write(staged_processed, processed)
            tables = parsed["tables"]
            entry = {
                "id": dataset_id,
                "filename": filename,
                "format": ext.lstrip("."),
                "kind": parsed["kind"],
                "status": "processed",
                "content_type": content_type,
                "size_bytes": staged_original.stat().st_size,
                "uploaded_at": datetime.now().astimezone().isoformat(),
                "record_count": sum(len(rows) for rows in tables.values()),
                "table_names": list(tables.keys()),
                "text_characters": len(parsed["text"] or ""),
                "metadata": parsed["metadata"],
                "processed_file": processed_path.name,
            }

            # Parsing completes before the live files are replaced.
            os.replace(staged_original, original_path)
            os.replace(staged_processed, processed_path)
            catalog[dataset_id] = entry
            try:
                save_catalog()
            except Exception:
                if old_entry is None:
                    catalog.pop(dataset_id, None)
                else:
                    catalog[dataset_id] = old_entry
                raise

            # Clean up an old original if the replacement changed extension.
            if old_entry:
                old_ext = str(old_entry.get("format", "")).casefold()
                if old_ext and old_ext != ext.lstrip("."):
                    with suppress(FileNotFoundError):
                        (ORIGINALS_DIR / f"{dataset_id}.{old_ext}").unlink()
            return entry
        finally:
            with suppress(FileNotFoundError):
                staged_original.unlink()
            with suppress(FileNotFoundError):
                staged_processed.unlink()


def shutil_copy(source: Path, destination: Path) -> None:
    import shutil
    shutil.copyfile(source, destination)


def read_processed(dataset_id: str) -> dict[str, Any]:
    entry = catalog.get(dataset_id)
    if not entry:
        raise HTTPException(404, "Dataset not found")
    path = PROCESSED_DIR / entry["processed_file"]
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.exception("Processed dataset missing/corrupt: %s", dataset_id)
        raise HTTPException(503, "Dataset content is temporarily unavailable") from exc


def ingest_path(path: Path) -> dict[str, Any] | None:
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        if seen_files.get(str(path)) == stamp:
            return None
        if stat.st_size > MAX_UPLOAD_BYTES:
            raise ValueError(f"File exceeds {MAX_UPLOAD_BYTES} bytes")
        entry = store_dataset(path, path.name)
        seen_files[str(path)] = stamp
        archive_dir = INCOMING_DIR / ".ingested"
        archive_dir.mkdir(parents=True, exist_ok=True)
        archived = archive_dir / f"{entry['id']}_{path.name}"
        os.replace(path, archived)
        logger.info("Ingested file %s as dataset %s", path.name, entry["id"])
        return entry
    except Exception as exc:
        try:
            stat = path.stat()
            seen_files[str(path)] = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            pass
        logger.warning("Could not ingest incoming file %s: %s", path.name, exc)
        return None


async def folder_watcher() -> None:
    while True:
        try:
            INCOMING_DIR.mkdir(parents=True, exist_ok=True)
            for path in INCOMING_DIR.iterdir():
                if path.is_file() and not path.name.startswith(".") and path.suffix.casefold() in SUPPORTED_EXTENSIONS:
                    await asyncio.to_thread(ingest_path, path)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Incoming folder scan failed")
        await asyncio.sleep(POLL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    for directory in (STORAGE_DIR, ORIGINALS_DIR, PROCESSED_DIR, INCOMING_DIR, KEY_FILE.parent):
        directory.mkdir(parents=True, exist_ok=True)
    load_catalog()
    # Keep the original Romania workbook as an example dataset on first run.
    seed_file = ROOT / "source.xlsx"
    if not catalog and seed_file.exists():
        await asyncio.to_thread(store_dataset, seed_file, seed_file.name,
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    task = asyncio.create_task(folder_watcher(), name="universal-file-watcher")
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="Universal File Data API",
    description="Upload, automatically ingest, inspect and query common tabular and document file formats.",
    version="4.0.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Allow browser pages served from other origins (e.g. Live Server on :5500)
# to call the API with the X-API-Key header. Preflight OPTIONS must not require auth.
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5500,http://127.0.0.1:5500").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    # JSON key management requests send Content-Type and the credential header.
    # Both must be approved during the browser's CORS preflight (including PUT).
    allow_headers=["X-API-Key", "Content-Type"],
)


@app.get("/", tags=["Info"])
async def root(_: dict = Depends(require_scope("read"))):
    return {
        "name": app.title,
        "version": app.version,
        "supported_formats": sorted(SUPPORTED_EXTENSIONS),
        "endpoints": ["/datasets", "/datasets/{dataset_id}", "/datasets/{dataset_id}/tables",
                      "/datasets/{dataset_id}/records", "/datasets/{dataset_id}/text",
                      "/datasets/{dataset_id}/file", "/upload", "/admin/status", "/admin/keys",
                      "/admin/keys/{key_id}/datasets", "/docs"],
    }


@app.get("/health", tags=["Info"])
async def health(principal: dict = Depends(require_scope("read"))):
    count = len(catalog) if "admin" in principal.get("scopes", []) else sum(
        1 for dataset_id in principal.get("dataset_ids", []) if dataset_id in catalog
    )
    return {"status": "ok", "datasets": count}


@app.get("/ui", tags=["Info"], include_in_schema=False)
async def upload_ui():
    # Same-origin upload page: works through port forwards/tunnels without CORS issues.
    # The API key is entered by the user at runtime, never embedded in the page.
    html = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Universal File Data API</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 720px; margin: 40px auto; padding: 0 16px; }
  input, button { font-size: 15px; padding: 8px; margin: 4px 0; }
  button { cursor: pointer; }
  pre { background: #f4f4f4; padding: 12px; white-space: pre-wrap; word-break: break-all; min-height: 20px; }
  label { display: block; margin-top: 12px; font-weight: 600; }
</style>
</head>
<body>
  <h2>Universal File Data API</h2>
  <p>This page is served by the API, so requests stay on the same origin.</p>
  <label>API key (admin scope)</label>
  <input type="password" id="key" placeholder="rcv_..." size="44">
  <button type="button" onclick="checkApi()">Check API</button>
  <label>File</label>
  <input type="file" id="f">
  <div><button type="button" onclick="upload()">Upload</button></div>
  <label for="dataset-id">Dataset ID to delete</label>
  <input type="text" id="dataset-id" placeholder="Dataset ID">
  <button type="button" onclick="deleteDataset()">Delete dataset</button>
  <pre id="out"></pre>
  <script>
    const out = (text) => document.getElementById("out").textContent = text;
    const key = () => document.getElementById("key").value.trim();
    const authHeaders = () => ({ "X-API-Key": key() });
    function validateKey() {
      if (!key()) { out("Enter your admin API key."); return false; }
      return true;
    }
    async function checkApi() {
      if (!validateKey()) return;
      out("Checking API...");
      try {
        const res = await fetch("/admin/status", { headers: authHeaders() });
        const body = await res.text();
        out("API reachable (HTTP " + res.status + ")\\n" + body);
      } catch (err) {
        out("Could not reach this API: " + err);
      }
    }
    async function upload() {
      if (!validateKey()) return;
      const file = document.getElementById("f").files[0];
      if (!file) { out("ERROR: Select a file first."); return; }
      out("Uploading " + file.name + " (" + file.size + " bytes)...");
      const fd = new FormData();
      fd.append("file", file);
      try {
        const res = await fetch("/upload", {
          method: "POST",
          headers: authHeaders(),
          body: fd
        });
        const body = await res.text();
        let response;
        try { response = JSON.parse(body); } catch { response = body; }
        out("HTTP " + res.status + "\\n" + (typeof response === "string" ? response : JSON.stringify(response, null, 2)));
      } catch (err) {
        out("Upload failed: " + err);
      }
    }
    async function deleteDataset() {
      if (!validateKey()) return;
      const datasetId = document.getElementById("dataset-id").value.trim();
      if (!datasetId) { out("Enter a dataset ID first."); return; }
      if (!confirm("Delete dataset " + datasetId + " and its stored original file?")) return;
      try {
        const res = await fetch("/datasets/" + encodeURIComponent(datasetId), {
          method: "DELETE",
          headers: authHeaders()
        });
        if (res.status === 204) { out("Dataset deleted."); return; }
        const body = await res.text();
        out("HTTP " + res.status + "\\n" + body);
      } catch (err) {
        out("Delete failed: " + err);
      }
    }
  </script>
</body>
</html>"""
    from fastapi.responses import HTMLResponse
    return HTMLResponse(html)


@app.get("/formats", tags=["Info"])
async def formats(_: dict = Depends(require_scope("read"))):
    return {
        "tabular": sorted(TABULAR_EXTENSIONS),
        "documents": sorted(DOCUMENT_EXTENSIONS),
        "note": "Scanned PDFs and DOCX files are not OCR-processed; image formats and arbitrary binary formats are not parsed.",
    }


@app.get("/datasets", tags=["Datasets"])
async def list_datasets(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    principal: dict = Depends(require_scope("read")),
):
    items = sorted(catalog.values(), key=lambda item: item["uploaded_at"], reverse=True)
    if "admin" not in principal.get("scopes", []):
        assigned = set(principal.get("dataset_ids", []))
        items = [item for item in items if item["id"] in assigned]
    return {"count": len(items), "limit": limit, "offset": offset, "data": items[offset:offset + limit]}


@app.get("/datasets/{dataset_id}", tags=["Datasets"])
async def get_dataset(dataset_id: str, principal: dict = Depends(require_scope("read"))):
    ensure_dataset_access(dataset_id, principal)
    return catalog[dataset_id]


@app.get("/datasets/{dataset_id}/tables", tags=["Datasets"])
async def get_tables(dataset_id: str, principal: dict = Depends(require_scope("read"))):
    ensure_dataset_access(dataset_id, principal)
    parsed = read_processed(dataset_id)
    return {
        name: {"record_count": len(rows), "columns": list(rows[0].keys()) if rows else []}
        for name, rows in parsed["tables"].items()
    }


@app.get("/datasets/{dataset_id}/records", tags=["Datasets"])
async def get_records(
    dataset_id: str,
    table: str | None = Query(None, min_length=1, max_length=200),
    limit: int | None = Query(None, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    principal: dict = Depends(require_scope("read")),
):
    ensure_dataset_access(dataset_id, principal)
    parsed = read_processed(dataset_id)
    if table is None:
        names = list(parsed["tables"])
        if len(names) == 1:
            table = names[0]
        elif "data" in parsed["tables"]:
            table = "data"
        else:
            raise HTTPException(400, "This dataset has multiple tables; specify the table query parameter")
    if table not in parsed["tables"]:
        raise HTTPException(404, f"Table or sheet '{table}' not found")
    rows = parsed["tables"][table]
    selected_rows = rows[offset:offset + limit] if limit is not None else rows[offset:]
    return {"dataset_id": dataset_id, "table": table, "count": len(rows),
            "limit": len(selected_rows), "offset": offset, "data": selected_rows}


@app.get("/datasets/{dataset_id}/text", tags=["Datasets"])
async def get_text(dataset_id: str, principal: dict = Depends(require_scope("read"))):
    ensure_dataset_access(dataset_id, principal)
    parsed = read_processed(dataset_id)
    if parsed["kind"] != "document":
        raise HTTPException(409, "This dataset is not a text document")
    return {"dataset_id": dataset_id, "text": parsed["text"], "characters": len(parsed["text"] or "")}


@app.post("/upload", status_code=status.HTTP_201_CREATED, tags=["Admin"])
async def upload_file(
    file: UploadFile = File(...),
    _: dict = Depends(require_scope("admin")),
):
    if not file.filename:
        raise HTTPException(400, "A filename is required")
    extension = Path(file.filename).suffix.casefold()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(415, f"Unsupported file type. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    temp_path = STORAGE_DIR / f".upload-{uuid.uuid4().hex}{extension}"
    size = 0
    try:
        STORAGE_DIR.mkdir(parents=True, exist_ok=True)
        with temp_path.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"File exceeds {MAX_UPLOAD_BYTES} bytes")
                target.write(chunk)
        entry = await asyncio.to_thread(store_dataset, temp_path, Path(file.filename).name, file.content_type)
        return {"message": "File ingested", "dataset": entry}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("File upload rejected: %s", exc)
        raise HTTPException(422, f"Could not process file: {exc}") from exc
    finally:
        await file.close()
        with suppress(FileNotFoundError):
            temp_path.unlink()


@app.get("/datasets/{dataset_id}/file", tags=["Datasets"])
async def download_original(dataset_id: str, principal: dict = Depends(require_scope("read"))):
    from fastapi.responses import FileResponse
    ensure_dataset_access(dataset_id, principal)
    entry = catalog.get(dataset_id)
    if not entry:
        raise HTTPException(404, "Dataset not found")
    original_path = ORIGINALS_DIR / f"{dataset_id}.{entry['format']}"
    if not original_path.is_file():
        raise HTTPException(404, "Original file is no longer available")
    return FileResponse(original_path, filename=entry["filename"], media_type=entry.get("content_type") or "application/octet-stream")


@app.delete("/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["Admin"])
async def delete_dataset(dataset_id: str, _: dict = Depends(require_scope("admin"))):
    with catalog_lock:
        entry = catalog.pop(dataset_id, None)
        if not entry:
            raise HTTPException(404, "Dataset not found")
        for path in (ORIGINALS_DIR / f"{dataset_id}.{entry['format']}", PROCESSED_DIR / entry["processed_file"]):
            with suppress(FileNotFoundError):
                path.unlink()
        save_catalog()
    with key_lock:
        records = key_records()
        changed = False
        for record in records:
            assigned = record.get("dataset_ids", [])
            if isinstance(assigned, list) and dataset_id in assigned:
                record["dataset_ids"] = [value for value in assigned if value != dataset_id]
                changed = True
        if changed:
            save_key_records(records)
    return None


@app.get("/admin/status", tags=["Admin"])
async def admin_status(_: dict = Depends(require_scope("admin"))):
    return {"datasets": len(catalog), "storage_dir": str(STORAGE_DIR),
            "incoming_dir": str(INCOMING_DIR), "poll_interval_seconds": POLL_SECONDS}


@app.get("/admin/keys", tags=["Admin"])
async def list_api_keys(_: dict = Depends(require_scope("admin"))):
    with key_lock:
        records = key_records()
        backup = key_backup()
        # Migrate plaintext values written by older dashboard versions.
        migrated = False
        for item in records:
            secret = item.pop("api_key", None)
            if secret and item.get("id") not in backup:
                backup[str(item["id"])] = str(secret)
                migrated = True
        if migrated:
            save_key_backup(backup)
            save_key_records(records)
        return [{**{field: item.get(field) for field in ("id", "name", "scopes", "dataset_ids", "created_at", "enabled")},
                 "api_key": backup.get(str(item.get("id")))} for item in records]


@app.post("/admin/keys", status_code=status.HTTP_201_CREATED, tags=["Admin"])
async def create_api_key(payload: ApiKeyCreateRequest, _: dict = Depends(require_scope("admin"))):
    name = payload.name.strip()
    if not name:
        raise HTTPException(422, "Key name cannot be blank")
    dataset_ids = list(dict.fromkeys(payload.dataset_ids)) if payload.scope == "read" else []
    unknown_ids = [dataset_id for dataset_id in dataset_ids if dataset_id not in catalog]
    if unknown_ids:
        raise HTTPException(422, f"Unknown dataset ID(s): {', '.join(unknown_ids)}")
    raw_key = "rcv_" + secrets.token_urlsafe(32)
    record = {
        "id": secrets.token_hex(8),
        "name": name,
        "sha256": hashlib.sha256(raw_key.encode()).hexdigest(),
        "scopes": [payload.scope],
        "dataset_ids": dataset_ids,
        "created_at": datetime.now().astimezone().isoformat(),
        "enabled": True,
    }
    with key_lock:
        records = key_records()
        backup = key_backup()
        for item in records:
            secret = item.pop("api_key", None)
            if secret:
                backup.setdefault(str(item.get("id")), str(secret))
        records.append(record)
        backup[record["id"]] = raw_key
        save_key_backup(backup)
        save_key_records(records)
    # Plaintext is returned only once, at creation.
    return {"key": raw_key, "record": {field: record[field] for field in ("id", "name", "scopes", "dataset_ids", "created_at", "enabled")}}


@app.put("/admin/keys/{key_id}/datasets", tags=["Admin"])
async def assign_key_datasets(
    key_id: str,
    payload: DatasetAssignmentRequest,
    _: dict = Depends(require_scope("admin")),
):
    dataset_ids = list(dict.fromkeys(payload.dataset_ids))
    unknown_ids = [dataset_id for dataset_id in dataset_ids if dataset_id not in catalog]
    if unknown_ids:
        raise HTTPException(422, f"Unknown dataset ID(s): {', '.join(unknown_ids)}")
    with key_lock:
        records = key_records()
        record = next((item for item in records if item.get("id") == key_id), None)
        if record is None:
            raise HTTPException(404, "API key not found")
        if "admin" in record.get("scopes", []):
            raise HTTPException(409, "Admin keys have access to all datasets; assignments apply to read keys")
        record["dataset_ids"] = dataset_ids
        save_key_records(records)
    return {"key_id": key_id, "dataset_ids": dataset_ids}


@app.delete("/admin/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["Admin"])
async def delete_api_key(key_id: str, caller: dict[str, str] = Depends(require_scope("admin"))):
    with key_lock:
        records = key_records()
        backup = key_backup()
        for item in records:
            secret = item.pop("api_key", None)
            if secret:
                backup.setdefault(str(item.get("id")), str(secret))
        record = next((item for item in records if item.get("id") == key_id), None)
        if record is None:
            raise HTTPException(404, "API key not found")
        if secrets.compare_digest(key_id, caller["id"]):
            raise HTTPException(409, "Cannot delete the key used for this request; authenticate with another admin key")
        records.remove(record)
        backup.pop(key_id, None)
        save_key_records(records)
        save_key_backup(backup)
    return None


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    schema.setdefault("components", {}).setdefault("securitySchemes", {})["ApiKeyAuth"] = {
        "type": "apiKey", "in": "header", "name": "X-API-Key"
    }
    schema["components"]["securitySchemes"]["ApiKeyQuery"] = {
        "type": "apiKey", "in": "query", "name": "key"
    }
    for path_item in schema.get("paths", {}).values():
        for operation in path_item.values():
            if isinstance(operation, dict):
                operation["security"] = [{"ApiKeyAuth": []}, {"ApiKeyQuery": []}]
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi


@app.get("/openapi.json", include_in_schema=False)
async def protected_openapi(_: dict = Depends(require_scope("read"))):
    return app.openapi()


@app.get("/docs", include_in_schema=False)
async def protected_docs(_: dict = Depends(require_scope("read"))):
    return get_swagger_ui_html(openapi_url="/openapi.json", title=f"{app.title} - Swagger UI")
