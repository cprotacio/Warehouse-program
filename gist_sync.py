import streamlit as st
import urllib.request
import json
import os

LOCAL_SYNC_FILE = "warehouse_sync.json"
GIST_FILENAME = "warehouse_sync.json"

def _api_url(gid):
    return "".join(["https://", "api.", "github.com", "/gists/", gid])

def _get_creds():
    try:
        gid = st.secrets.get("GIST_ID", "").strip()
        tok = st.secrets.get("GIST_TOKEN", "").strip()
        return gid, tok
    except Exception:
        return "", ""

def _read_local():
    if os.path.exists(LOCAL_SYNC_FILE):
        try:
            with open(LOCAL_SYNC_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {
                    "queue": data.get("queue", list()),
                    "locations": data.get("locations", dict()),
                    "orders": data.get("orders", list()),
                }
        except Exception:
            pass
    return {"queue": list(), "locations": dict(), "orders": list()}

def _write_local(data):
    with open(LOCAL_SYNC_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def load_sync_state():
    """Pulls latest queue, locations & orders from Secret Gist; falls back to local file if offline."""
    gid, tok = _get_creds()
    if gid and tok:
        try:
            req = urllib.request.Request(
                _api_url(gid),
                headers={
                    "Authorization": f"token {tok}",
                    "Accept": "application/vnd.github.v3+json",
                    "User-Agent": "BinningScannerApp"
                }
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                raw = payload.get("files", {}).get(GIST_FILENAME, {}).get("content", "{}")
                data = json.loads(raw) if raw.strip() else {}
                state = {
                    "queue": data.get("queue", list()),
                    "locations": data.get("locations", dict()),
                    "orders": data.get("orders", list()),
                }
                _write_local(state)
                return state, True
        except Exception:
            pass
    return _read_local(), False

def save_sync_state(state):
    """Saves locally immediately and pushes to Secret Gist."""
    _write_local(state)
    gid, tok = _get_creds()
    if not (gid and tok):
        return False
    try:
        body = json.dumps({
            "files": {
                GIST_FILENAME: {
                    "content": json.dumps(state, indent=2)
                }
            }
        }).encode("utf-8")
        req = urllib.request.Request(
            _api_url(gid),
            data=body,
            method="PATCH",
            headers={
                "Authorization": f"token {tok}",
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json",
                "User-Agent": "BinningScannerApp"
            }
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            return resp.status in (200, 201)
    except Exception:
        return False
