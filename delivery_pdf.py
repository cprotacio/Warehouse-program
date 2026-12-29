import pymupdf as fitz
import pandas as pd
import csv
from datetime import datetime

COLUMNS = ["Date", "Order#", "Make", "Part#", "Qty Req", "Qty Rcv", "Delivered", "Notes"]

def get_order_type(o):
    s = o.strip().upper()
    return "ROJ" if s.startswith("ROJ") else ("...J" if s.endswith("J") or s == "JULIET" else "OTHER")

def import_warehouse_csv(uploaded_file, mark_delivered=True):
    raw_text = uploaded_file.getvalue().decode("utf-8", errors="replace").splitlines()
    parsed = []
    cur_date = datetime.now().strftime("%Y-%m-%d")
    cur_ord, cur_make, offset = "", "", 0

    for row in csv.reader(raw_text):
        if not any(c.strip() for c in row):
            continue
        up = [c.strip().upper() for c in row]
        if "ORDER NUMBER" in up and "PRODUCT NUMBER" in up:
            offset = up.index("DATE") if "DATE" in up else 0
            cur_ord, cur_make = "", ""
            continue

        def cell(i):
            p = offset + i
            return row[p].strip() if p < len(row) else ""

        c_date, c_ord, c_make, c_part, c_qty = cell(0), cell(1), cell(3), cell(4), cell(5)
        if c_date and ("DECEMBER" in c_date.upper() or ("2026-" not in c_date and "/" not in c_date)):
            continue
        if c_date:
            cur_date = c_date
        if c_ord:
            cur_ord = c_ord.upper()
            cur_make = c_make.upper() if c_make else ""
        elif c_make:
            cur_make = c_make.upper()

        qty_v = c_qty if c_qty.isdigit() else "1"
        if c_part and cur_ord:
            parsed.append({
                "Date": cur_date, "Order#": cur_ord,
                "Make": cur_make, "Part#": c_part.upper(), "Qty Req": qty_v, "Qty Rcv": qty_v,
                "Delivered": cur_date if mark_delivered else "", "Notes": "Imported",
            })

        nb_make, nb_part = cell(7), cell(8)
        if nb_part and "RECEIVED BUT NO BINNING" not in nb_part.upper():
            parsed.append({
                "Date": cur_date, "Order#": "NO-BINNING",
                "Make": nb_make.upper(), "Part#": nb_part.upper(), "Qty Req": "1", "Qty Rcv": "1",
                "Delivered": cur_date if mark_delivered else "", "Notes": "No binning",
            })

    return pd.DataFrame(parsed, columns=COLUMNS)

def build_delivery_pdf(df, label):
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text(fitz.Point(35, 45), f"ORDER RECONCILIATION - {label.upper()}", fontsize=13, fontname="helv")
    page.insert_text(fitz.Point(35, 63), f"Generated: {datetime.now().strftime('%d %b %Y  %H:%M')}", fontsize=9, fontname="helv")
    y = 92
    for x, h in [(35, "Date"), (95, "Order#"), (170, "Make"), (205, "Part#"), (315, "Rcv/Req"), (365, "Delivered"), (455, "Customer / Notes")]:
        page.insert_text(fitz.Point(x, y), h, fontsize=8.5, fontname="helv")
    page.draw_line(fitz.Point(35, y + 4), fitz.Point(560, y + 4), width=1)
    y += 19
    for _, r in df.iterrows():
        if y > 790:
            page, y = doc.new_page(width=595, height=842), 45
        page.insert_text(fitz.Point(35, y), str(r["Date"])[:10], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(95, y), str(r["Order#"])[:12], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(170, y), str(r["Make"])[:5], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(205, y), str(r["Part#"])[:17], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(320, y), f"{r['Qty Rcv']}/{r['Qty Req']}", fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(365, y), str(r["Delivered"])[:14], fontsize=8, fontname="helv", color=(0, 0.55, 0))
        page.insert_text(fitz.Point(455, y), str(r["Notes"])[:20], fontsize=8, fontname="helv")
        y += 16
    out = doc.tobytes()
    doc.close()
    return out
