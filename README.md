# Universal File Data API

A file-oriented data service built with FastAPI. Upload a supported file or place it in a watched folder; the service stores the original, parses the contents, and exposes each file as a protected dataset. Dataset records retain their original column names and do not require a fixed schema.

The repository also includes a browser control dashboard for dataset exploration and API key management. Read keys can be restricted to an explicit list of dataset IDs, so separate clients can only discover and query their assigned datasets.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Create and manage API keys](#create-and-manage-api-keys)
- [Assign datasets to clients](#assign-datasets-to-clients)
- [Use the control dashboard](#use-the-control-dashboard)
- [API authentication](#api-authentication)
- [API reference](#api-reference)
- [Power Automate](#power-automate)
- [Supported formats and parsing](#supported-formats-and-parsing)
- [Automatic folder ingestion](#automatic-folder-ingestion)
- [Storage layout and backup](#storage-layout-and-backup)
- [Configuration](#configuration)
- [Deployment and security](#deployment-and-security)
- [Troubleshooting](#troubleshooting)
- [Tests](#tests)

## Features

- Ingest multiple independent files without defining a shared database schema.
- Preserve source filenames, columns, worksheet names, and original files.
- Query tabular rows or extracted document text through authenticated endpoints.
- Create admin and read-only API keys; store only key hashes in the main key registry.
- Keep recoverable key values in a separate private backup file for the admin dashboard.
- Assign each read-only key one or more datasets; access checks apply to listings, metadata, tables, records, text, and original-file downloads.
- Upload through the API or automatically ingest files from a watched folder.
- Browse the API through the protected Swagger UI at `/docs`.

## Requirements

- Python 3.11 or newer.
- [`uv`](https://docs.astral.sh/uv/) for dependency and command management.
- A writable project data directory, or configured writable paths for storage, incoming files, and key stores.

## Quick start

The repository includes `.env.example` as a reference for optional configuration. Runtime data, API keys, and uploaded files are intentionally excluded from source control.

From the project directory:

```bash
uv sync
uv run python generate_api_key.py create --name "Owner" --scope admin
uv run fastapi run --host 0.0.0.0 --port 8000
```

The key creation command prints the new key once and saves its recoverable value in the protected backup file. Copy it to a password manager or secret store. Do not put it in source code or commit it.

Open the API at `http://127.0.0.1:8000`. The server binds to `0.0.0.0` so it can be reached through a local port forward or container mapping; use `localhost` or the forwarded address in a browser, rather than entering `0.0.0.0` as the API URL.

The service initializes `storage/`, `incoming/`, and `keys/` as needed. This repository does not include sample or runtime data; upload your own files after creating an admin API key.

### Windows Command Prompt

```bat
uv sync
uv run python generate_api_key.py create --name "Owner" --scope admin
uv run fastapi run --host 0.0.0.0 --port 8000
```

Keep the terminal running while using the API. Stop the server with `Ctrl+C`.

## Create and manage API keys

There are two scopes:

| Scope | Intended use | Access |
|---|---|---|
| `admin` | Owner and control dashboard | Read all datasets, upload and delete datasets, create/manage keys, and assign datasets |
| `read` | Client, Power Automate, or other consumer | Read only the datasets assigned to that key |

Permissions are enforced by the API on every request. A `read` key can use read endpoints only, and dataset reads are further restricted to that key's assigned dataset IDs. Uploads, dataset deletion, API key listing/creation/deletion, and dataset-access changes require an `admin` key. Calling those URLs directly does not bypass the check: the API returns `403 Forbidden` for a valid read key. Admin access is determined from exact scope values in the key store; malformed scope entries are rejected.

Create keys from the command line:

```bash
# Admin key for the dashboard and dataset administration
uv run python generate_api_key.py create --name "Owner" --scope admin

# Read-only key; it starts with no dataset access
uv run python generate_api_key.py create --name "Analytics Client" --scope read
```

The CLI also supports:

```bash
uv run python generate_api_key.py list
uv run python generate_api_key.py revoke --id KEY_ID
uv run python generate_api_key.py delete --id KEY_ID
```

`revoke` disables a key but retains its record and backed-up value. `delete` permanently removes the record and backup value. The dashboard’s **Delete** action also permanently deletes a key. Do not delete the only admin key: authenticate with a different admin key when deleting one.

`list` prints recoverable key values to the terminal. Treat its output as secret. The admin key-list endpoint and dashboard can also reveal values stored in the protected backup file. Older keys for which only a hash exists cannot be recovered; create replacement keys for those clients.

## Assign datasets to clients

Read keys use a `dataset_ids` allowlist. A newly created read key has an empty allowlist and therefore sees no datasets.

1. Open the dashboard and connect using an admin key.
2. In **API key management**, refresh the key list.
3. For the client’s read key, open **Dataset access**, select one or more datasets, and save access.
4. Give the client only its read key and the API address.

The API filters `GET /datasets` to each read key’s assignments and checks access again when a client requests dataset metadata, tables, records, document text, or the original file. An unknown or unassigned dataset ID returns `404 Dataset not found`, so the API does not disclose whether an inaccessible dataset exists. Admin keys can access all datasets.

You can also update assignments through the admin API:

```bash
curl -X PUT "http://localhost:8000/admin/keys/KEY_ID/datasets" \
  -H "X-API-Key: YOUR_ADMIN_KEY" \
  -H "Content-Type: application/json" \
  -d '{"dataset_ids":["DATASET_ID_1","DATASET_ID_2"]}'
```

An empty list removes all dataset access from that read key:

```json
{"dataset_ids": []}
```

Deleting a dataset automatically removes its ID from all key assignments.

## Use the control dashboard

The primary dashboard is [`universal-file-data-dashboard25.html`](universal-file-data-dashboard25.html). Keep the adjacent [`universal-file-data-dashboard25-modules/`](universal-file-data-dashboard25-modules/) directory with it; the HTML loads its stylesheet and JavaScript ES modules from there.

Serve the project folder over HTTP. For example, use VS Code Live Server on port `5500` and open:

```text
http://127.0.0.1:5500/universal-file-data-dashboard25.html
```

Do not open the HTML directly as a `file://` URL. Browser ES modules require HTTP hosting. The dashboard can:

- connect to an API and save the connection in that browser’s local storage;
- check the API and browse the datasets visible to the current key;
- inspect worksheets, query all records, search returned rows, and export JSON;
- upload files and delete datasets with an admin key;
- create keys, reveal/copy backed-up key values, assign datasets to read keys, and permanently delete keys.

The dashboard defaults to `http://127.0.0.1:8000`. When using a remote development container or port-forwarding environment, use the forwarded API address shown by that environment. If the dashboard and API have different browser origins, add the exact dashboard origin to `CORS_ORIGINS` and restart the API.

The API also serves a simpler same-origin upload page at `http://127.0.0.1:8000/ui`.

## API authentication

All protected endpoints accept either an `X-API-Key` header or a `key` query parameter. Prefer the header for scripts, integrations, and Power Automate:

```bash
curl -H "X-API-Key: YOUR_READ_KEY" \
  "http://localhost:8000/datasets"
```

A query parameter is convenient for manually opening a browser GET URL:

```text
http://localhost:8000/datasets?key=YOUR_READ_KEY
```

Query-string keys can be retained in browser history and copied into logs, screenshots, or shared links. Avoid sharing a URL that contains a real key. Never send an admin key to a client that only needs read access.

## API reference

All examples assume the API is at `http://localhost:8000`. Replace the host and identifiers as needed. `X-API-Key` is required unless the endpoint is explicitly public; this service’s API endpoints are protected.

### Information and datasets

| Method | Path | Purpose | Required scope |
|---|---|---|---|
| `GET` | `/` | API information and route overview | read |
| `GET` | `/health` | Health and dataset count visible to this key | read |
| `GET` | `/formats` | Supported formats | read |
| `GET` | `/datasets?limit=100&offset=0` | List datasets visible to this key | read |
| `GET` | `/datasets/{id}` | Dataset metadata | read |
| `GET` | `/datasets/{id}/tables` | Worksheet/table names, row counts, and columns | read |
| `GET` | `/datasets/{id}/records` | Return all rows by default | read |
| `GET` | `/datasets/{id}/text` | Extracted text for a document dataset | read |
| `GET` | `/datasets/{id}/file` | Download the original file | read |

`/datasets` is paginated: `limit` defaults to 100 and has a maximum of 1,000; `offset` defaults to 0.

For records, `limit` and `offset` are optional. If omitted, the endpoint returns all rows. When supplied, `limit` must be between 1 and 5,000; `offset` must be zero or greater. For an Excel file with one worksheet, the API infers the worksheet name. If a workbook has multiple worksheets, pass the desired worksheet in `table`:

```text
GET /datasets/DATASET_ID/records?table=Sheet1
```

For CSV, TSV, JSON, JSONL/NDJSON, and Parquet datasets, the table is normally named `data`. If a dataset has multiple tables and no `table` can be inferred, the API returns `400` and asks for a table name.

Example: retrieve every row from a dataset with one worksheet:

```bash
curl -H "X-API-Key: YOUR_READ_KEY" \
  "http://localhost:8000/datasets/DATASET_ID/records"
```

The response contains `dataset_id`, `table`, `count`, `limit`, `offset`, and a `data` array. With no pagination parameters, `data` contains the complete table.

### Upload and administration

| Method | Path | Purpose | Required scope |
|---|---|---|---|
| `POST` | `/upload` | Upload and ingest one file as multipart form data | admin |
| `DELETE` | `/datasets/{id}` | Delete dataset, original, processed data, and assignments | admin |
| `GET` | `/admin/status` | Storage paths and service status | admin |
| `GET` | `/admin/keys` | List key metadata and backed-up key values | admin |
| `POST` | `/admin/keys` | Create a read or admin key | admin |
| `PUT` | `/admin/keys/{key_id}/datasets` | Replace a read key’s dataset allowlist | admin |
| `DELETE` | `/admin/keys/{key_id}` | Permanently delete a key and its backup value | admin |
| `GET` | `/docs` | Protected Swagger UI | read |
| `GET` | `/openapi.json` | Protected OpenAPI schema | read |

Upload a file with curl:

```bash
curl -X POST "http://localhost:8000/upload" \
  -H "X-API-Key: YOUR_ADMIN_KEY" \
  -F "file=@customers.csv"
```

Create a key through the admin API:

```bash
curl -X POST "http://localhost:8000/admin/keys" \
  -H "X-API-Key: YOUR_ADMIN_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Client 1","scope":"read","dataset_ids":["DATASET_ID"]}'
```

The response contains the new plaintext key once and the key’s metadata. Store the key securely. It is also written to the private key backup file for authorized admin recovery.

## Power Automate

Use an **HTTP** action to call the API. The cloud flow must be able to reach the API over the network; `localhost` in a cloud flow refers to the cloud service, not your computer. Use a reachable HTTPS deployment or an appropriate private-network gateway for a local/on-premises API.

For a GET request:

- **Method:** `GET`
- **URI:** `https://YOUR_API_HOST/datasets/DATASET_ID/records`
- **Headers:** `X-API-Key` = the client’s read-only API key

No `limit` or `offset` is needed to retrieve all rows. Include `?table=WORKSHEET_NAME` only when you need to choose a worksheet from a multi-sheet workbook. Assign the dataset to the read key before using the flow.

The response’s `data` property is an array of records. Use **Parse JSON** on the HTTP response body when you need dynamic content for later actions. Store the key in a protected connection/environment secret and enable secure inputs/outputs on actions that handle it. Do not place an admin key in a client flow.

## Supported formats and parsing

| Category | Formats | Behavior |
|---|---|---|
| Delimited text | CSV, TSV | Parsed into a table named `data`; source column names are preserved and common text encodings are tried |
| Excel | XLSX, XLS, XLSM | Each worksheet becomes a separate table with its original worksheet name |
| JSON | JSON | Arrays become rows; a top-level object is preserved as a record |
| JSON Lines | JSONL, NDJSON | Each non-empty line becomes a row |
| Columnar | Parquet | Parsed into a table named `data` |
| Text | TXT, Markdown | Text is returned through `/text` |
| Web document | HTML, HTM | Markup is reduced to extracted text |
| PDF | PDF | Embedded text is extracted; scanned/image-only PDFs require a separate OCR process |
| Word document | DOCX | Paragraph text is extracted |

Images, audio, video, archives, email formats, database files, and other unsupported binary formats are rejected. Adding an extension to the allowlist alone is not enough; ingestion requires a format-specific parser.

## Automatic folder ingestion

The service scans the configured incoming directory every five seconds by default. Put supported files directly in `incoming/`; nested folders are not scanned. Successfully processed files are moved to `incoming/.ingested/` and are also stored as datasets. Unsupported files are ignored by the watcher. Upload through `/upload` for an immediate result and a structured error response if parsing fails.

## Storage layout and backup

Default paths are relative to the project:

```text
storage/
  catalog.json             Dataset metadata and catalog
  originals/                Uploaded/source files
  processed/                Parsed tables and extracted text
incoming/                   Watched folder
incoming/.ingested/          Successfully ingested folder files
keys/api_keys.json          Key metadata and SHA-256 hashes
../.<project>-private/
  api_keys_backup.json      Recoverable plaintext API keys
```

The exact private backup location can be changed with `API_KEYS_BACKUP_FILE`. Keep it outside the dashboard’s static web root and source control. The `keys/` directory is ignored by its local `.gitignore`; verify your own Git ignore rules and deployment packaging before publishing this project.

Back up the catalog, originals, processed data, key registry, and private key backup together. Restoring only the key registry preserves authentication hashes but will not restore old plaintext key values in the dashboard. Restoring only the backup file does not create valid keys by itself.

## Configuration

Set environment variables before starting the API:

| Variable | Default | Description |
|---|---|---|
| `API_KEYS_FILE` | `keys/api_keys.json` | Key metadata and hashes |
| `API_KEYS_BACKUP_FILE` | Sibling private folder `api_keys_backup.json` | Recoverable key values; keep private and persistent |
| `STORAGE_DIR` | `storage/` | Parent directory for catalog, original files, and parsed data |
| `INCOMING_DIR` | `incoming/` | Watched folder for automatic ingestion |
| `FILE_POLL_SECONDS` | `5` | Incoming-folder scan interval |
| `MAX_UPLOAD_BYTES` | `52428800` (50 MiB) | Maximum uploaded or watched-file size |
| `MAX_ROWS_PER_DATASET` | `200000` | Maximum rows parsed in a table |
| `MAX_EXTRACTED_TEXT_CHARS` | `2000000` | Maximum extracted document text |
| `CORS_ORIGINS` | `http://localhost:5500,http://127.0.0.1:5500` | Comma-separated allowed browser origins |

For a different Live Server port, add the exact origin, such as `http://127.0.0.1:5501`. For a hosted dashboard, use its full origin, including scheme and port. CORS is a browser restriction; it does not make an otherwise private API reachable from Power Automate or the public internet.

## Deployment and security

- Serve the API over HTTPS outside a trusted local development environment.
- Keep admin keys only with operators who need full access. Give each client its own read key and a small dataset allowlist.
- Use the `X-API-Key` header where possible. Query-string keys may end up in browser history, access logs, or copied links.
- Protect `keys/api_keys.json` and `api_keys_backup.json`; never serve either file from a static web server or commit them to source control.
- Persist `storage/`, `incoming/`, `keys/`, and the private key backup folder when running in a container or cloud environment.
- Run a single application worker/replica with this JSON catalog and folder watcher. Multiple workers or replicas can have separate in-memory catalogs and race on filesystem operations; use a shared database and distributed coordination before scaling out.
- Enforce upload size limits at the reverse proxy as well as in the application.
- This project uses local filesystem storage and JSON key/catalog files; it is not a multi-tenant database service with transactional storage.
- PDF extraction does not include OCR.

## Troubleshooting

### `401 Unauthorized`

The key is missing, invalid, revoked, or not loaded by the running API. Confirm the request sends `X-API-Key` (or `?key=` for a GET), then restart the API if you changed the configured key-store path.

### `403 Forbidden`

The key is valid but lacks the required scope. Upload, dataset deletion, and key management require an admin key.

### `404 Dataset not found`

The dataset ID may be incorrect, deleted, or not assigned to this read key. Admins can inspect the full catalog; read keys see only their assignments.

### `404 Table or sheet not found`

For a workbook, specify the worksheet’s exact name with `?table=WORKSHEET_NAME`. Use `/datasets/{id}/tables` to see valid names. A one-sheet workbook is selected automatically when `table` is omitted.

### `400` requesting records from a multi-sheet workbook

Pass the `table` query parameter to choose a worksheet. Omitting `limit` and `offset` still returns all rows in that worksheet.

### `TypeError: Failed to fetch` in the dashboard

Confirm the API is running, the dashboard’s API address points to its reachable host, and the dashboard’s exact browser origin is listed in `CORS_ORIGINS`. The API allows the dashboard’s `X-API-Key` and JSON `Content-Type` headers. Restart FastAPI after changing environment variables or backend code.

### Port 8000 is already in use on Windows

Find the process ID and stop only the process that owns the port:

```bat
netstat -ano | findstr :8000
tasklist /FI "PID eq 1234"
taskkill /PID 1234 /F
```

Replace `1234` with the PID reported by `netstat`. If it is already the correct API process, leave it running instead of starting another server.

### Dashboard scripts do not load

Keep `universal-file-data-dashboard25-modules/` beside the HTML and serve both over HTTP. Do not open the page with `file://`.

## Tests

Install the optional test dependencies and run the test suite:

```bash
uv sync --extra test
uv run pytest
```

The suite covers authentication and scopes, file parsing, dataset deletion, and protected API documentation.
