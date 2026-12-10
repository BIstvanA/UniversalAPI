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


def grant_reader_access"