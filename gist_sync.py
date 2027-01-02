import json
import os
from database import db_load_sync_state, db_save_sync_state

LOCAL_SYNC_FILE = "warehouse_sync.json"

def _read_local():
    if os.path.exists(LOCAL_SYNC_FILE):
        try:
            with open(LOCAL_SYNC_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {
                    "queue": data.get("queue", []),
                    "locations": data.get("locations", {}),
                    "orders": data.get("orders", []),
                }
        except Exception:
            pass
    return {"queue": [], "locations": {}, "orders": []}

def _write_local(data):
    try:
        with open(LOCAL_SYNC_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

def load_sync_state():
    """Pulls latest queue & locations from Neon PostgreSQL; falls back to local file if offline."""
    state, online = db_load_sync_state()
    if online:
        state.setdefault("orders", [])
        _write_local(state)
        return state, True
    return _read_local(), False

def save_sync_state(state):
    """Saves locally immediately and pushes to Neon PostgreSQL."""
    _write_local(state)
    return db_save_sync_state(state)
