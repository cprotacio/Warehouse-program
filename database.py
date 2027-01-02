import streamlit as st
import psycopg2
import pandas as pd
from datetime import datetime

def get_conn():
    # Fails fast after 4 seconds if warehouse Wi-Fi drops, preventing app freezes
    return psycopg2.connect(st.secrets["DB_URL"], connect_timeout=4)

def init_db():
    with get_conn() as conn:
        with conn.cursor() as cur:
            # Tab 1: Binning report progress
            cur.execute("""
                CREATE TABLE IF NOT EXISTS report_lines (
                    report_name TEXT, line_id TEXT, page INTEGER, order_num TEXT,
                    make TEXT, part TEXT, qty_req INTEGER, qty_done INTEGER,
                    already_routed BOOLEAN, chk_x REAL,
                    rect_x0 REAL, rect_y0 REAL, rect_x1 REAL, rect_y1 REAL,
                    updated_at TIMESTAMP,
                    PRIMARY KEY (report_name, line_id)
                )
            """)
            # Audit log of all scans
            cur.execute("""
                CREATE TABLE IF NOT EXISTS scan_logs (
                    id SERIAL PRIMARY KEY, timestamp TIMESTAMP, report_name TEXT,
                    part TEXT, order_num TEXT, qty_scanned INTEGER, status TEXT, destination TEXT
                )
            """)
            # Tab 2: Received but no binning
            cur.execute("""
                CREATE TABLE IF NOT EXISTS received_items (
                    id SERIAL PRIMARY KEY, rcv_date DATE DEFAULT CURRENT_DATE,
                    make TEXT, shipment_num TEXT, order_num TEXT, part_num TEXT,
                    description TEXT, qty INTEGER, status TEXT, time_str TEXT,
                    loc_queued BOOLEAN DEFAULT FALSE, archived BOOLEAN DEFAULT FALSE
                )
            """)
            # Tab 3: ROJ / ...J Order delivery tracker
            cur.execute("""
                CREATE TABLE IF NOT EXISTS delivery_orders (
                    id SERIAL PRIMARY KEY, date_str TEXT, order_num TEXT,
                    make TEXT, part_num TEXT, qty_req TEXT, qty_rcv TEXT,
                    delivered_str TEXT, notes TEXT
                )
            """)
            # Tab 4: Mobile location queue & permanent bin locations
            cur.execute("""
                CREATE TABLE IF NOT EXISTS location_queue (
                    id TEXT PRIMARY KEY, make TEXT, part_num TEXT, qty INTEGER,
                    order_ref TEXT, suggested_loc TEXT, added_time TEXT
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS part_locations (
                    part_num TEXT PRIMARY KEY, bin_loc TEXT, updated_at TIMESTAMP
                )
            """)
            # Shared Part Description Cache
            cur.execute("""
                CREATE TABLE IF NOT EXISTS parts_cache (
                    part_num TEXT PRIMARY KEY, description TEXT
                )
            """)
        conn.commit()

# --- TAB 1: BINNING REPORT ---
def save_report_lines(report_name, lines):
    try:
        now = datetime.now()
        with get_conn() as conn:
            with conn.cursor() as cur:
                for l in lines:
                    cur.execute("""
                        INSERT INTO report_lines VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (report_name, line_id) DO UPDATE SET
                            qty_done = EXCLUDED.qty_done,
                            already_routed = EXCLUDED.already_routed,
                            updated_at = EXCLUDED.updated_at
                    """, (
                        report_name, l["id"], l["page"], l["order"], l["make"], l["part"],
                        l["qty_req"], l["qty_done"], bool(l["already_routed"]), l["chk_x"],
                        l["rect"][0], l["rect"][1], l["rect"][2], l["rect"][3], now
                    ))
            conn.commit()
    except Exception:
        pass

def load_report_lines(report_name):
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT line_id, page, order_num, make, part, qty_req, qty_done, already_routed, chk_x, rect_x0, rect_y0, rect_x1, rect_y1 FROM report_lines WHERE report_name = %s", (report_name,))
                rows = cur.fetchall()
        return None if not rows else [
            {"id": r[0], "page": r[1], "order": r[2], "make": r[3], "part": r[4], "qty_req": r[5],
             "qty_done": r[6], "already_routed": r[7], "chk_x": r[8], "rect": (r[9], r[10], r[11], r[12])}
            for r in rows
        ]
    except Exception:
        return None

def log_scan(report_name, part, order_num, qty_scanned, status, destination=""):
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO scan_logs (timestamp, report_name, part, order_num, qty_scanned, status, destination) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                            (datetime.now(), report_name, part, order_num, qty_scanned, status, destination))
            conn.commit()
    except Exception:
        pass

# --- TAB 2: RECEIVING ---
def load_active_receiving():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT make, shipment_num, order_num, part_num, description, qty, status, time_str, loc_queued FROM received_items WHERE archived = FALSE ORDER BY id ASC")
            rows = cur.fetchall()
    return [{"Make": r[0], "Shipment#": r[1], "Order#": r[2], "Part#": r[3], "Description": r[4], "Qty": r[5], "Status": r[6], "Time": r[7], "Loc_Queued": r[8]} for r in rows]

def upsert_received_item(make, ship_num, ord_num, part_num, desc, qty, status, time_str, loc_queued):
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, qty, loc_queued FROM received_items WHERE archived = FALSE AND part_num = %s AND shipment_num = %s AND order_num = %s", (part_num, ship_num, ord_num))
                ex = cur.fetchone()
                if ex:
                    cur.execute("UPDATE received_items SET qty = %s, time_str = %s, loc_queued = %s, description = %s WHERE id = %s",
                                (ex[1] + qty, time_str, ex[2] or loc_queued, desc, ex[0]))
                else:
                    cur.execute("INSERT INTO received_items (make, shipment_num, order_num, part_num, description, qty, status, time_str, loc_queued) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                                (make, ship_num, ord_num, part_num, desc, qty, status, time_str, loc_queued))
            conn.commit()
    except Exception:
        pass

def sync_receiving_edits(records):
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM received_items WHERE archived = FALSE")
                for r in records:
                    cur.execute("INSERT INTO received_items (make, shipment_num, order_num, part_num, description, qty, status, time_str, loc_queued, archived) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,FALSE)",
                                (r.get("Make", ""), r.get("Shipment#", ""), r.get("Order#", ""), r.get("Part#", ""), r.get("Description", "UNKNOWN PART"), int(r.get("Qty", 1)), r.get("Status", "RECEIVED"), r.get("Time", ""), bool(r.get("Loc_Queued", False))))
            conn.commit()
    except Exception:
        pass

def archive_current_receiving():
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE received_items SET archived = TRUE WHERE archived = FALSE")
            conn.commit()
    except Exception:
        pass

# --- TAB 3: DELIVERY TRACKER ---
def db_load_tracker(cols):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT date_str, order_num, make, part_num, qty_req, qty_rcv, delivered_str, notes FROM delivery_orders ORDER BY id DESC")
            rows = cur.fetchall()
    return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)

def db_save_tracker(df):
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM delivery_orders")
                for _, r in df.iloc[::-1].iterrows():
                    cur.execute("INSERT INTO delivery_orders (date_str, order_num, make, part_num, qty_req, qty_rcv, delivered_str, notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                                (str(r.get("Date", "")), str(r.get("Order#", "")), str(r.get("Make", "")), str(r.get("Part#", "")),
                                 str(r.get("Qty Req", "1")), str(r.get("Qty Rcv", "1")), str(r.get("Delivered", "")), str(r.get("Notes", ""))))
            conn.commit()
    except Exception:
        pass

# --- TAB 4: LOCATION QUEUE & BINS ---
def db_load_sync_state():
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT part_num, bin_loc FROM part_locations")
                locs = dict(cur.fetchall())
                cur.execute("SELECT id, make, part_num, qty, order_ref, suggested_loc, added_time FROM location_queue ORDER BY added_time ASC")
                q_rows = cur.fetchall()
        queue = [{"id": r[0], "Make": r[1], "Part#": r[2], "Qty": r[3], "Ref": r[4], "Suggested_Loc": r[5], "Added": r[6]} for r in q_rows]
        return {"locations": locs, "queue": queue}, True
    except Exception:
        return {"locations": {}, "queue": []}, False

def db_save_sync_state(state):
    try:
        now = datetime.now()
        with get_conn() as conn:
            with conn.cursor() as cur:
                for p, b in state.get("locations", {}).items():
                    cur.execute("INSERT INTO part_locations (part_num, bin_loc, updated_at) VALUES (%s,%s,%s) ON CONFLICT (part_num) DO UPDATE SET bin_loc = EXCLUDED.bin_loc, updated_at = EXCLUDED.updated_at", (p, b, now))
                cur.execute("DELETE FROM location_queue")
                for q in state.get("queue", []):
                    cur.execute("INSERT INTO location_queue (id, make, part_num, qty, order_ref, suggested_loc, added_time) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                                (q["id"], q.get("Make", ""), q["Part#"], int(q["Qty"]), q.get("Ref", ""), q.get("Suggested_Loc", ""), q.get("Added", "")))
            conn.commit()
        return True
    except Exception:
        return False

# --- PART CACHE ---
def db_load_cache():
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT part_num, description FROM parts_cache")
                return dict(cur.fetchall())
    except Exception:
        return {}

def db_save_to_cache(part_num, desc):
    if not desc or desc == "UNKNOWN PART":
        return
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO parts_cache (part_num, description) VALUES (%s,%s) ON CONFLICT (part_num) DO UPDATE SET description = EXCLUDED.description",
                            (part_num.strip().upper(), desc.strip().upper()))
            conn.commit()
    except Exception:
        pass
