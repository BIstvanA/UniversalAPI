import hashlib
import io
import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture
def client(tmp_path, monkeypatch):
    key_file = tmp_path / "keys.json"
    key_file.write_text(json.dumps({"keys": [
        {"id": "reader", "name": "reader", "sha256": hashlib.sha256(b"read-key").hexdigest(), "scopes": ["read"], "enabled": True},
        {"id": "admin", "name": "admin", "sha256": hashlib.sha256(b"admin-key").hexdigest(), "scopes": ["admin"], "enabled": True},
    ]}))
    monkeypatch.setattr(main, "KEY_FILE", key_file)
    monkeypatch.setattr(main, "STORAGE_DIR", tmp_path / "storage")
    monkeypatch.setattr(main, "ORIGINALS_DIR", tmp_path / "storage" / "originals")
    monkeypatch.setattr(main, "PROCESSED_DIR", tmp_path / "storage" / "processed")
    monkeypatch.setattr(main, "CATALOG_FILE", tmp_path / "storage" / "catalog.json")
    monkeypatch.setattr(main, "INCOMING_DIR", tmp_path / "incoming")
    with TestClient(main.app) as c:
        yield c


def auth(scope="admin"):
    return {"X-API-Key": "admin-key" if scope == "admin" else "read-key"}


def upload(client, filename, content, scope="admin", content_type="application/octet-stream"):
    return client.post("/upload", headers=auth(scope),
                       files={"file": (filename, content, content_type)})


def grant_reader_access(client, dataset_id):
    response = client.put(
        "/admin/keys/reader/datasets",
        headers=auth("admin"),
        json={"dataset_ids": [dataset_id]},
    )
    assert response.status_code == 200, response.text


def test_authentication_and_scopes(client):
    assert client.get("/datasets").status_code == 401
    assert client.post("/upload", headers=auth("read")).status_code == 403
    assert client.get("/datasets", headers=auth("read")).status_code == 200


def test_csv_is_ingested_without_fixed_column_names(client):
    response = upload(client, "customers.csv", b"customer,amount\nAlice,12\nBob,19\n")
    assert response.status_code == 201, response.text
    dataset_id = response.json()["dataset"]["id"]
    grant_reader_access(client, dataset_id)
    result = client.get(f"/datasets/{dataset_id}/records", headers=auth("read"))
    assert result.status_code == 200
    assert result.json()["data"][0] == {"customer": "Alice", "amount": 12}


def test_uploading_same_filename_overwrites_existing_dataset(client):
    first = upload(client, "customers.csv", b"name,amount\\nAlice,10\\n", content_type="text/csv")
    assert first.status_code == 201, first.text
    original_id = first.json()["dataset"]["id"]

    second = upload(client, "customers.csv", b"name,amount\\nBob,25\\nCara,30\\n", content_type="text/csv")
    assert second.status_code == 201, second.text
    assert second.json()["dataset"]["id"] == original_id

    catalog = client.get("/datasets", headers=auth()).json()
    matches = [item for item in catalog["data"] if item["filename"] == "customers.csv"]
    assert len(matches) == 1
    assert matches[0]["id"] == original_id
    assert matches[0]["record_count"] == 2

    records = client.get(f"/datasets/{original_id}/records", headers=auth()).json()["data"]
    assert records == [{"name": "Bob", "amount": 25}, {"name": "Cara", "amount": 30}]


def test_invalid_same_filename_replacement_keeps_existing_dataset(client):
    first = upload(client, "stable.json", b'{"value":"original"}')
    assert first.status_code == 201, first.text
    dataset_id = first.json()["dataset"]["id"]

    second = upload(client, "stable.json", b"{invalid json")
    assert second.status_code == 422

    records = client.get(f"/datasets/{dataset_id}/records", headers=auth()).json()["data"]
    assert records == [{"value": "original"}]


def test_json_nested_objects_are_preserved(client):
    payload = json.dumps([{"person": {"name": "Ada"}, "tags": ["a", "b"]}]).encode()
    response = upload(client, "records.json", payload)
    assert response.status_code == 201, response.text
    dataset_id = response.json()["dataset"]["id"]
    grant_reader_access(client, dataset_id)
    rows = client.get(f"/datasets/{dataset_id}/records", headers=auth("read")).json()["data"]
    assert rows == [{"person": {"name": "Ada"}, "tags": ["a", "b"]}]


def test_xlsx_preserves_multiple_sheets(client):
    data = io.BytesIO()
    with pd.ExcelWriter(data, engine="openpyxl") as writer:
        pd.DataFrame([{"code": "X1", "label": "one"}]).to_excel(writer, sheet_name="Alpha", index=False)
        pd.DataFrame([{"other": 2}]).to_excel(writer, sheet_name="Beta", index=False)
    response = upload(client, "book.xlsx", data.getvalue())
    assert response.status_code == 201, response.text
    dataset_id = response.json()["dataset"]["id"]
    grant_reader_access(client, dataset_id)
    tables = client.get(f"/datasets/{dataset_id}/tables", headers=auth("read")).json()
    assert set(tables) == {"Alpha", "Beta"}
    beta = client.get(f"/datasets/{dataset_id}/records?table=Beta", headers=auth("read")).json()
    assert beta["data"] == [{"other": 2}]


def test_text_document_extraction(client):
    response = upload(client, "notes.md", b"# Hello\\nUniversal ingestion.", content_type="text/markdown")
    assert response.status_code == 201, response.text
    dataset_id = response.json()["dataset"]["id"]
    grant_reader_access(client, dataset_id)
    extracted = client.get(f"/datasets/{dataset_id}/text", headers=auth("read")).json()
    assert "Universal ingestion" in extracted["text"]


def test_unsupported_extension_rejected(client):
    response = upload(client, "binary.exe", b"not executable")
    assert response.status_code == 415


def test_dataset_deletion_requires_admin(client):
    response = upload(client, "sample.json", b'{"a":1}')
    dataset_id = response.json()["dataset"]["id"]
    assert client.delete(f"/datasets/{dataset_id}", headers=auth("read")).status_code == 403
    assert client.delete(f"/datasets/{dataset_id}", headers=auth()).status_code == 204
    assert client.get(f"/datasets/{dataset_id}", headers=auth("read")).status_code == 404


def test_docs_are_protected(client):
    assert client.get("/docs").status_code == 401
    assert client.get("/docs", headers=auth("read")).status_code == 200
    assert client.get("/openapi.json", headers=auth("read")).json()["components"]["securitySchemes"]["ApiKeyAuth"]["name"] == "X-API-Key"


def test_invalid_json_does_not_create_dataset(client):
    before = client.get("/datasets", headers=auth("read")).json()["count"]
    response = upload(client, "broken.json", b"{bad json")
    assert response.status_code == 422
    assert client.get("/datasets", headers=auth("read")).json()["count"] == before
