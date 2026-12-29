import pandas as pd
import csv
from datetime import datetime

COLUMNS = ["Date", "Order#", "Type", "Make", "Part#", "Qty Req", "Qty Rcv", "Status", "Delivered", "Notes"]

def get_order_type(o):
    s = o.strip().upper()
    return "ROJ" if s.startswith("ROJ") else ("...J" if s.endswith("J") or s == "JULIET" else "OTHER")

def _parse_rows(rows_iter, st_val, mark_delivered, sheet_label=""):
    parsed = []
    cur_date = datetime.now().strftime("%Y-%m-%d")
    cur_order, cur_make, offset = "", "", 0

    for row in rows_iter:
        row_str = [str(c).strip() for c in row]
        if not any(row_str):
            continue

        up = [c.upper() for c in row_str]
        if "ORDER NUMBER" in up and "PRODUCT NUMBER" in up:
            offset = up.index("DATE") if "DATE" in up else 0
            cur_order, cur_make = "", ""
            continue

        def cell(i):
            pos = offset + i
            return row_str[pos] if pos < len(row_str) else ""

        c_date, c_ord, c_make, c_part, c_qty = cell(0), cell(1), cell(3), cell(4), cell(5)

        if c_date and ("DECEMBER" in c_date.upper() or ("202" not in c_date and "/" not in c_date)):
            continue
        if c_date:
            cur_date = c_date[:10]
        if c_ord:
            cur_order = c_ord.upper()
            cur_make = c_make.upper() if c_make else ""
        elif c_make:
            cur_make = c_make.upper()

        note_txt = f"Imported ({sheet_label})" if sheet_label else "Imported"

        if c_part and cur_order:
            q_clean = c_qty if c_qty.isdigit() else "1"
            parsed.append({
                "Date": cur_date, "Order#": cur_order, "Type": get_order_type(cur_order),
                "Make": cur_make, "Part#": c_part.upper(),
                "Qty Req": q_clean, "Qty Rcv": q_clean,
                "Status": st_val, "Delivered": cur_date if mark_delivered else "", "Notes": note_txt,
            })

        nb_make, nb_part = cell(7), cell(8)
        if nb_part and "RECEIVED BUT NO BINNING" not in nb_part.upper():
            parsed.append({
                "Date": cur_date, "Order#": "NO-BINNING", "Type": "OTHER",
                "Make": nb_make.upper(), "Part#": nb_part.upper(),
                "Qty Req": "1", "Qty Rcv": "1",
                "Status": st_val, "Delivered": cur_date if mark_delivered else "", "Notes": "Received no binning",
            })

    return parsed

def parse_uploaded_sheet(uploaded_file, mark_delivered=True):
    """Read CSV or ALL sheets/tabs of an Excel (.xlsx/.xls) workbook."""
    fname = uploaded_file.name.lower()
    st_val = "DELIVERED" if mark_delivered else "READY TO DELIVER"
    all_rows = []

    if fname.endswith(".xlsx") or fname.endswith(".xls"):
        # sheet_name=None loads a dictionary of {sheet_name: DataFrame} for every tab in the file
        sheets_dict = pd.read_excel(uploaded_file, sheet_name=None, header=None, dtype=str)
        for s_name, raw_df in sheets_dict.items():
            raw_df = raw_df.fillna("")
            all_rows.extend(_parse_rows(raw_df.values.tolist(), st_val, mark_delivered, s_name))
    else:
        raw_text = uploaded_file.getvalue().decode("utf-8", errors="replace").splitlines()
        all_rows.extend(_parse_rows(list(csv.reader(raw_text)), st_val, mark_delivered))

    return pd.DataFrame(all_rows, columns=COLUMNS)
