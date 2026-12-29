import streamlit as st
import pandas as pd
import fitz  # PyMuPDF
from io import BytesIO
from datetime import datetime, date
from streamlit_qrcode_scanner import qrcode_scanner

st.set_page_config(page_title="Warehouse Scanning and Delivery", layout="centered")
st.title("Warehouse Scanning and Delivery")

# Initialize state across all three tabs
if "pdf_items" not in st.session_state:
    st.session_state.pdf_items = []
if "pdf_bytes" not in st.session_state:
    st.session_state.pdf_bytes = None
if "scan_alert" not in st.session_state:
    st.session_state.scan_alert = None
if "pending_qty_item" not in st.session_state:
    st.session_state.pending_qty_item = None
if "blind_items" not in st.session_state:
    st.session_state.blind_items = []
if "delivered_orders" not in st.session_state:
    st.session_state.delivered_orders = []
if "current_make" not in st.session_state:
    st.session_state.current_make = ""
if "pending_order_scan" not in st.session_state:
    st.session_state.pending_order_scan = None
if "last_binning_cam" not in st.session_state:
    st.session_state.last_binning_cam = None
if "last_order_cam" not in st.session_state:
    st.session_state.last_order_cam = None
if "scanned_part_prefill" not in st.session_state:
    st.session_state.scanned_part_prefill = ""


def to_excel_bytes(df):
    """Converts a DataFrame into downloadable .xlsx bytes."""
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Delivered Orders")
    return output.getvalue()


def parse_binning_pdf(file_bytes):
    """
    Extracts Make, Product Number, Product Description, and Quantity using PyMuPDF.
    """
    items = []
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    for page_num, page in enumerate(doc):
        tables = page.find_tables()
        for table in tables:
            for row in table.extract():
                if not row or len(row) < 4:
                    continue
                clean_row = [cell.strip().replace("\n", " ") if cell else "" for cell in row]

                # Skip header rows
                if any(h in clean_row[0].lower() for h in ["make", "brand"]):
                    continue

                make, prod_num, desc, qty_str = clean_row[0], clean_row[1], clean_row[2], clean_row[3]
                try:
                    qty = int(float(qty_str))
                except ValueError:
                    continue

                items.append({
                    "id": len(items),
                    "page": page_num,
                    "make": make,
                    "product_number": prod_num,
                    "description": desc,
                    "expected_qty": qty,
                    "actual_qty": 0,
                    "done": False,
                })
    return items


def process_binning_scan(raw_code):
    """Matches a scanned or typed product number against the loaded PDF items."""
    code = raw_code.strip().lower()
    if not code:
        return

    matched_item = next(
        (i for i in st.session_state.pdf_items if i["product_number"].lower() == code),
        None
    )

    if matched_item is None:
        st.session_state.scan_alert = (
            "error",
            f"NOT FOUND: '{raw_code.strip()}' does not exist in this PDF!"
        )
        st.session_state.pending_qty_item = None
    elif matched_item["done"]:
        st.session_state.scan_alert = (
            "warning",
            f"DUPLICATE SCAN: {matched_item['make']} {matched_item['product_number']} was already scanned "
            f"(Qty logged: {matched_item['actual_qty']}/{matched_item['expected_qty']})."
        )
        st.session_state.pending_qty_item = matched_item["id"]
    else:
        matched_item["done"] = True
        if matched_item["expected_qty"] > 1:
            matched_item["actual_qty"] = matched_item["expected_qty"]
            st.session_state.pending_qty_item = matched_item["id"]
            st.session_state.scan_alert = (
                "info",
                f"MULTI-QTY ITEM: {matched_item['make']} {matched_item['product_number']} expects "
                f"{matched_item['expected_qty']}. Confirm actual figure below:"
            )
        else:
            matched_item["actual_qty"] = 1
            st.session_state.pending_qty_item = None
            st.session_state.scan_alert = (
                "success",
                f"MATCHED: {matched_item['make']} {matched_item['product_number']} (Qty: 1)"
            )


def render_highlighted_pdf(file_bytes, items):
    """
    Highlights checked lines, adds a checkmark, stamps remaining counts per page,
    and returns preview PNG bytes + downloadable annotated PDF bytes.
    """
    doc = fitz.open(stream=file_bytes, filetype="pdf")

    for item in items:
        if item["done"] and item["product_number"]:
            page = doc[item["page"]]
            rects = page.search_for(item["product_number"])
            for r in rects:
                line_rect = fitz.Rect(20, r.y0 - 2, page.rect.width - 20, r.y1 + 2)
                annot = page.add_highlight_annot(line_rect)
                if item["actual_qty"] == item["expected_qty"]:
                    annot.set_colors(stroke=(0.4, 0.9, 0.4))
                else:
                    annot.set_colors(stroke=(1.0, 0.75, 0.2))
                annot.update()

                check_point = fitz.Point(8, r.y1 - 1)
                page.insert_text(
                    check_point,
                    "✓",
                    fontsize=11,
                    color=(0.0, 0.55, 0.0),
                )

    for page_idx, page in enumerate(doc):
        page_items = [i for i in items if i["page"] == page_idx]
        if page_items:
            rem_lines = sum(1 for i in page_items if not i["done"])
            rem_units = sum(max(0, i["expected_qty"] - i["actual_qty"]) for i in page_items)
            if rem_lines == 0 and rem_units == 0:
                stamp_text = f"Page {page_idx + 1}: COMPLETE"
                stamp_color = (0.0, 0.55, 0.0)
            else:
                stamp_text = f"Page {page_idx + 1}: {rem_lines} line(s) / {rem_units} unit(s) remaining"
                stamp_color = (0.8, 0.15, 0.15)

            stamp_rect = fitz.Rect(page.rect.width - 280, 10, page.rect.width - 15, 30)
            page.insert_textbox(
                stamp_rect,
                stamp_text,
                fontsize=9,
                align=fitz.TEXT_ALIGN_RIGHT,
                color=stamp_color,
            )

    page_images = []
    for page in doc:
        pix = page.get_pixmap(dpi=150)
        page_images.append(pix.tobytes("png"))

    return page_images, doc.tobytes()


tab_binning, tab_blind, tab_orders = st.tabs(["Binning", "Blind Receiving", "Delivered Orders"])

# --- TAB 1: BINNING (PDF SCAN, HIGHLIGHT & VERIFY) ---
with tab_binning:
    st.subheader("Binning Checklist")
    uploaded_file = st.file_uploader("Upload Binning PDF", type=["pdf"])

    if uploaded_file is not None:
        if st.session_state.get("current_file") != uploaded_file.name:
            st.session_state.current_file = uploaded_file.name
            st.session_state.pdf_bytes = uploaded_file.getvalue()
            st.session_state.pdf_items = parse_binning_pdf(st.session_state.pdf_bytes)
            st.session_state.scan_alert = None
            st.session_state.pending_qty_item = None
            st.session_state.last_binning_cam = None

    if st.session_state.pdf_items:
        use_bin_cam = st.toggle("Use Phone Camera Scanner", key="toggle_bin_cam")
        if use_bin_cam:
            cam_code = qrcode_scanner(key="binning_camera_scanner")
            if cam_code and cam_code != st.session_state.last_binning_cam:
                st.session_state.last_binning_cam = cam_code
                process_binning_scan(cam_code)
                st.rerun()

        with st.form("scanner_form", clear_on_submit=True):
            scanned_code = st.text_input(
                "Scan or Type Product Number",
                placeholder="Scan barcode here..."
            )
            scan_submitted = st.form_submit_button("Scan Item", use_container_width=True)

            if scan_submitted and scanned_code.strip():
                st.session_state.last_binning_cam = None
                process_binning_scan(scanned_code)

        if st.session_state.scan_alert:
            level, msg = st.session_state.scan_alert
            getattr(st, level)(msg)

        if st.session_state.pending_qty_item is not None:
            target = st.session_state.pdf_items[st.session_state.pending_qty_item]
            with st.container(border=True):
                st.write(
                    f"**Confirm Quantity for {target['make']} — {target['product_number']}** "
                    f"(PDF Expected: `{target['expected_qty']}`)"
                )
                new_qty = st.number_input(
                    "Enter actual figure received/binned:",
                    min_value=0,
                    value=target["actual_qty"],
                    step=1,
                    key=f"prompt_qty_{target['id']}"
                )
                if st.button("Confirm Figure", use_container_width=True):
                    target["actual_qty"] = new_qty
                    st.session_state.pending_qty_item = None
                    st.session_state.scan_alert = (
                        "success",
                        f"Saved {target['product_number']} with Qty: {new_qty} (Expected: {target['expected_qty']})"
                    )
                    st.rerun()

        total_lines = len(st.session_state.pdf_items)
        done_lines = sum(1 for item in st.session_state.pdf_items if item["done"])
        remaining_lines = total_lines - done_lines

        total_units = sum(item["expected_qty"] for item in st.session_state.pdf_items)
