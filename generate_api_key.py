"""Owner CLI for API key lifecycle. Plaintext is displayed only at creation."""
from __future__ import annotations
import argparse
import hashlib
import json
import secrets
import tempfile
import os
from datetime import datetime, timezone
from pathlib import Path

KEY_FILE = Path(os.getenv("API_KEYS_FILE", Path(__file__).parent / "keys" / "api_keys.json"))
PROJECT_ROOT = KEY_FILE.parent.parent
BACKUP_FILE = Path(os.getenv("API_KEYS_BACKUP_FILE", PROJECT_ROOT.parent / f".{PROJECT_ROOT.name}-private" / "api_keys_backup.json"))
VALID_SCOPES = {"read", "admin"}

def read_store():
    if not KEY_FILE.exists():
        return {"keys": []}
    data = json.loads(KEY_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise SystemExit("Key store is malformed; refusing to overwrite it")
    return data

def save_store(store):
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".api-keys-", dir=KEY_FILE.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(store, f, indent=2)
            f.flush(); os.fsync(f.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, KEY_FILE)
    finally:
        if os.path.exists(temp): os.unlink(temp)

def read_backup():
    if not BACKUP_FILE.exists():
        return {"keys": {}}
    data = json.loads(BACKUP_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
        raise SystemExit("Key backup is malformed; refusing to overwrite it")
    return data

def save_backup(backup):
    BACKUP_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".api-key-backup-", dir=BACKUP_FILE.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(backup, f, indent=2)
            f.flush(); os.fsync(f.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, BACKUP_FILE)
    finally:
        if os.path.exists(temp): os.unlink(temp)

parser = argparse.ArgumentParser(description="Manage Universal File Data API keys")
sub = parser.add_subparsers(dest="command", required=True)
create = sub.add_parser("create", help="Create a new key")
create.add_argument("--name", required=True)
create.add_argument("--scope", choices=sorted(VALID_SCOPES), default="read")
revoke = sub.add_parser("revoke", help="Disable a key but keep its record")
revoke.add_argument("--id", required=True)
delete = sub.add_parser("delete", help="Permanently delete a key record")
delete.add_argument("--id", required=True)
sub.add_parser("list", help="List key metadata and recoverable key values")
args = parser.parse_args()
store = read_store()
backup = read_backup()
migrated = False
for item in store["keys"]:
    secret = item.pop("api_key", None)
    if secret:
        backup["keys"].setdefault(str(item.get("id")), secret)
        migrated = True

if args.command == "create":
    if not args.name.strip(): raise SystemExit("--name cannot be blank")
    raw = "rcv_" + secrets.token_urlsafe(32)
    key_id = secrets.token_hex(8)
    store["keys"].append({"id": key_id, "name": args.name.strip(),
        "sha256": hashlib.sha256(raw.encode()).hexdigest(), "scopes": [args.scope],
        "dataset_ids": [],
        "created_at": datetime.now(timezone.utc).isoformat(), "enabled": True})
    backup["keys"][key_id] = raw
    save_backup(backup)
    save_store(store)
    print(f"Actual key is backed up in {BACKUP_FILE}; protect this file.")
    print(f"KEY ID: {key_id}\nSCOPE: {args.scope}\nAPI KEY: {raw}")
elif args.command == "revoke":
    found = False
    for item in store["keys"]:
        if item.get("id") == args.id and item.get("enabled") is True:
            item["enabled"] = False; found = True
    if not found: raise SystemExit("Enabled key ID not found")
    save_backup(backup); save_store(store); print(f"Revoked key {args.id}")
elif args.command == "delete":
    remaining = [item for item in store["keys"] if item.get("id") != args.id]
    if len(remaining) == len(store["keys"]):
        raise SystemExit("Key ID not found")
    store["keys"] = remaining
    backup["keys"].pop(args.id, None)
    save_backup(backup)
    save_store(store)
    print(f"Permanently deleted key {args.id}")
else:
    if migrated:
        save_backup(backup)
        save_store(store)
    for item in store["keys"]:
        secret = backup["keys"].get(str(item.get("id")), "Unavailable")
        print(f"{item.get('id')}  {item.get('name')}  key={secret}  scopes={item.get('scopes', ['read'])}  enabled={item.get('enabled', True)}  created={item.get('created_at', '')}")
