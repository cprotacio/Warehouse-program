import streamlit as st
import pymupdf as fitz
import re
from datetime import datetime
from collections import Counter
from receiving_tab import render_receiving_tab
from delivery_tab import render_delivery_tab, add_order_record
from location_tab import render_location_tab, queue_stock_for_location
from history_tab import render_history_tab
from part_lookup import save_to_cache
from database import init_db, save_report_lines, load_report_lines, log_scan

st.set_page_config(page_title="Warehouse Scanner", layout="wide")

# Initialize Neon PostgreSQL tables safely on startup
try:
    init_db()
except Exception as e:
    st.warning(f"Database offline mode: {e}")

st.title("Warehouse Parts Scanner")

tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "Binning Report Check-Off",
    "Received But No Binning",
    "Order Delivery Tracker (ROJ / ...J)",
    "Location Allocation (Mobile)",
    "Inventory & History Search"
])

def parse_report_lines(pdf_bytes):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    lines = []
    for page_idx, page in enumerate(doc):
        chk_headers = page.search_for("Chk")
        chk_x = chk_headers[0].x0 if chk_headers else page.rect.width - 130

        rcv_headers = [r for r in page.search_for("Rcv") if r.x0 < 400]
        qty_x_min = (rcv_headers[0].x0 - 25) if rcv_headers else 240
        qty_x_max = (rcv_headers[0].x1 + 25) if rcv_headers else 360

        rows = {}
        for w in page.get_text("words"):
            rows.setdefault(round(w[1], 1), []).append(w)

        for y_key in sorted(rows.keys()):
            rw = sorted(rows[y_key], key=lambda item: item[0])
            ow = [w for w in rw if w[0] < 55]
            pw = [w for w in rw if 55 <= w[0] <= 175]
            if not ow or not pw:
                continue
            ot = " ".join(w[4] for w in ow).upper()
            rp = " ".join(w[4] for w in pw).upper()
            if set(ot) <= {"-"} or set(rp) <= {"-"} or any(k in ot for k in ("ORDER#", "CASE", "TOTAL")) or "PART#" in rp or ot.startswith("**"):
                continue

            qty = 1
            for w in rw:
                if qty_x_min <= w[0] <= qty_x_max and w[4].isdigit():
                    qty = int(w[4])
                    break

            qty_done = 0
            for w in rw:
                if w[0] >= chk_x - 10:
                    txt = w[4].strip().upper()
                    if txt == "OK":
                        qty_done = qty
                        break
                    m = re.match(r"^(\d+)/(\d+)$", txt)
                    if m:
                        qty_done = min(int(m.group(1)), qty)
                        break

            tok = rp.split()
            if len(tok) >= 2 and len(tok[0]) in (2, 3) and tok[0].isalpha():
                make_code, cpart, tw = tok[0], f"{tok[0]} {tok[1]}", pw[:2]
            else:
                make_code, cpart, tw = "", tok[0], pw[:1]

            desc_words = [w[4] for w in rw if 175 < w[0] < qty_x_min]
            if desc_words:
                save_to_cache(cpart.split()[-1], " ".join(desc_words))

            lines.append({
                "id": f"{page_idx}_{y_key}",
                "page": page_idx,
                "order": ot,
                "make": make_code,
                "part": cpart,
                "qty_req": qty,
                "qty_done": qty_done,
                "already_routed": qty_done >= qty,
                "chk_x": chk_x,
                "rect": (min(w[0] for w in tw), min(w[1] for w in tw), max(w[2] for w in tw), max(w[3] for w in tw))
            })
    doc.close()
    return lines

def render_marked_pdf(base_pdf_bytes, lines):
    doc = fitz.open(stream=base_pdf_bytes, filetype="pdf")
    for l in lines:
        page, rect = doc[l["page"]], fitz.Rect(l["rect"])

        for annot in list(page.annots() or []):
            if annot.type[0] == 8 and annot.rect.intersects(rect):
                page.delete_annot(annot)

        if l["qty_done"] == 0:
            continue

        chk_erase_rect = fitz.Rect(l["chk_x"], rect.y0 - 2, l["chk_x"] + 45, rect.y1 + 2)
        page.draw_rect(chk_erase_rect, color=(1, 1, 1), fill=(1, 1, 1), overlay=True)

        done = l["qty_done"] >= l["qty_req"]
        fill_col = (0.4, 0.95, 0.4) if done else (1.0, 0.92, 0.2)

        hl_rect = fitz.Rect(rect.x0 - 2, rect.y0 - 1, rect.x1 + 2, rect.y1 + 1)
        page.draw_rect(hl_rect, color=None, fill=fill_col, fill_opacity=0.38, overlay=True)

        label = "OK" if done else f"{l['qty_done']}/{l['qty_req']}"
        page.insert_text(
            fitz.Point(l["chk_x"] + 3, rect.y1 - 1),
            label,
            fontsize=10 if done else 9,
            fontname="helv",
            color=(0, 0.55, 0) if done else (0.8, 0.45, 0),
            overlay=True
        )
    out = doc.tobytes()
    doc.close()
    return out

def route_checked_item(line, manual_roj_order=""):
    if line.get("already_routed"):
        return ""
    chosen_ord = manual_roj_order.strip().upper() or line["order"]
    line["already_routed"] = True
    if chosen_ord.startswith("ROJ") or chosen_ord.endswith("J"):
        add_order_record(chosen_ord, line["make"], line["part"], line["qty_done"], "PENDING DELIVERY", "From Binning")
        return f" -> Sent to Delivery ({chosen_ord})"
    queue_stock_for_location(line["make"], line["part"], line["qty_done"], chosen_ord)
    return " -> Sent to Location Queue (Mobile)"

for k, v in [
    ("base_pdf", None),
    ("file_name", None),
    ("lines", []),
    ("last_alert", None),
    ("scan_history", []),
    ("pending_id", None),
    ("pending_ord", "")
]:
    if k not in st.session_state:
        st.session_state[k] = v

with tab1:
    up = st.file_uploader("Upload Binning Report PDF", type=["pdf"])
    if up is not None and up.name != st.session_state.file_name:
        st.session_state.base_pdf = up.read()
        st.session_state.file_name = up.name

        # Check Neon PostgreSQL first to restore saved progress if browser refreshed
        saved_lines = None
        try:
            saved_lines = load_report_lines(up.name)
        except Exception:
            pass

        if saved_lines:
            st.session_state.lines = saved_lines
        else:
            st.session_state.lines = parse_report_lines(st.session_state.base_pdf)
            try:
                save_report_lines(up.name, st.session_state.lines)
            except Exception:
                pass

        resumed = sum(1 for l in st.session_state.lines if l["qty_done"] > 0)
        st.session_state.last_alert = ("info", f"Resumed saved progress from database: {resumed} line(s) already had scans.") if resumed else None
        st.session_state.scan_history = []
        st.session_state.pending_id = None
        st.session_state.pending_ord = ""

    if st.session_state.base_pdf:
        lines = st.session_state.lines
        tot_l = len(lines)
        done_l = sum(1 for l in lines if l["qty_done"] >= l["qty_req"])
        tot_units = sum(l["qty_req"] for l in lines)
        done_units = sum(l["qty_done"] for l in lines)

        if tot_l > 0 and done_l == tot_l:
            st.success(f"ALL {tot_l} LINES ({tot_units} UNITS) CHECKED OFF! No more items required.")
        else:
            st.info(f"Progress: {done_l}/{tot_l} lines ({done_units}/{tot_units} units) complete — {tot_units - done_units} units remaining")

        c1, c2 = st.columns([1.1, 1.9])
        with c1:
            pend = next((l for l in lines if l["id"] == st.session_state.pending_id), None)
            if pend:
                rem = pend["qty_req"] - pend["qty_done"]
                st.warning(f"**{pend['part']}** requires **{pend['qty_req']}** units (Remaining: **{rem}**)")
                with st.form("qty_form"):
                    eq = st.number_input("Confirm quantity counted:", min_value=1, max_value=rem, value=rem, step=1)
                    ord_override = st.text_input("ROJ / ...J Order# (Optional)", value=st.session_state.pending_ord)
                    b1, b2 = st.columns(2)
                    ok_q = b1.form_submit_button("Confirm Qty")
                    no_q = b2.form_submit_button("Cancel")
                if ok_q:
                    pend["qty_done"] += int(eq)
                    st.session_state.pending_id = None
                    st.session_state.pending_ord = ""
                    full = pend["qty_done"] >= pend["qty_req"]
                    dest_msg = route_checked_item(pend, ord_override) if full else ""
                    status_tag = "OK" if full else "PARTIAL"
                    try:
                        save_report_lines(st.session_state.file_name, lines)
                        log_scan(st.session_state.file_name, pend["part"], pend["order"], int(eq), status_tag, dest_msg)
                    except Exception:
                        pass
                    st.session_state.scan_history.insert(0, f"{status_tag}: {pend['part']} ({pend['qty_done']}/{pend['qty_req']}){dest_msg}")
                    st.session_state.last_alert = ("success" if full else "warning", f"{'Checked off' if full else 'Partial'}: {pend['part']} ({pend['qty_done']}/{pend['qty_req']}){dest_msg}")
                    st.rerun()
                if no_q:
                    st.session_state.pending_id = None
                    st.session_state.pending_ord = ""
                    st.rerun()
            else:
                with st.form("scan_form", clear_on_submit=True):
                    p_in = st.text_input("Scan Barcode or Type Part#")
                    roj_in = st.text_input("Include in ROJ / ...J Order# (Optional — auto-adds to Delivery)")
                    sub = st.form_submit_button("Check Off")
                if sub and p_in.strip():
                    q = p_in.strip().upper()
                    matches = [l for l in lines if q in l["part"]]
                    if not matches:
                        st.session_state.last_alert = ("error", f"DOES NOT EXIST: '{p_in.strip()}'")
                    else:
                        nxt = next((l for l in matches if l["qty_done"] < l["qty_req"]), None)
                        if not nxt:
                            st.session_state.scan_history.insert(0, f"DOUBLE-UP: {matches[0]['part']}")
                            st.session_state.last_alert = ("warning", f"DOUBLE-UP: '{matches[0]['part']}' already complete!")
                        elif nxt["qty_req"] > 1:
                            st.session_state.pending_id = nxt["id"]
                            st.session_state.pending_ord = roj_in.strip().upper()
                            st.session_state.last_alert = None
                        else:
                            nxt["qty_done"] = 1
                            dest_msg = route_checked_item(nxt, roj_in)
                            try:
                                save_report_lines(st.session_state.file_name, lines)
                                log_scan(st.session_state.file_name, nxt["part"], nxt["order"], 1, "OK", dest_msg)
                            except Exception:
                                pass
                            st.session_state.scan_history.insert(0, f"OK: {nxt['part']}{dest_msg}")
                            st.session_state.last_alert = ("success", f"Checked off: {nxt['part']}{dest_msg}")
                    st.rerun()

            if st.session_state.last_alert:
                getattr(st, st.session_state.last_alert[0])(st.session_state.last_alert[1])

            mpdf = render_marked_pdf(st.session_state.base_pdf, lines)
            today_str = datetime.now().strftime("%d-%m-%Y")
            base_stem = re.sub(r"_\d{2}-\d{2}-\d{4}$", "", re.sub(r"\.pdf$", "", st.session_state.file_name, flags=re.I))
            if not base_stem.startswith("Checked_"):
                base_stem = f"Checked_{base_stem}"
            out_name = f"{base_stem}_{today_str}.pdf"
            st.download_button("Download Completed PDF", data=mpdf, file_name=out_name, mime="application/pdf")

            rem_units = Counter()
            for l in lines:
                if l["qty_done"] < l["qty_req"]:
                    rem_units[l["part"]] += (l["qty_req"] - l["qty_done"])

            if rem_units:
                st.subheader("Remaining")
                for p, qty_left in rem_units.items():
                    st.write(f"⬜ **{p}** — Qty: **{qty_left}**")

            if st.session_state.scan_history:
                with st.expander("Scan Log", expanded=True):
                    for e in st.session_state.scan_history:
                        st.write(e)

        with c2:
            with st.container(height=780):
                doc = fitz.open(stream=mpdf, filetype="pdf")
                for i, page in enumerate(doc):
                    st.image(page.get_pixmap(dpi=150).tobytes("png"), caption=f"Page {i + 1}", use_container_width=True)
                doc.close()

with tab2:
    render_receiving_tab()

with tab3:
    render_delivery_tab()

with tab4:
    render_location_tab()

with tab5:
    render_history_tab()
