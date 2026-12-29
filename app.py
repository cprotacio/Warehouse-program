import streamlit as st
import pandas as pd
import fitz  # PyMuPDF
from io import BytesIO
from datetime import datetime, date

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

    if st.session_state.pdf_items:
        with st.form("scanner_form", clear_on_submit=True):
            scanned_code = st.text_input(
                "Scan or Type Product Number",
                placeholder="Scan barcode here..."
            )
            scan_submitted = st.form_submit_button("Scan Item", use_container_width=True)

            if scan_submitted and scanned_code.strip():
                code = scanned_code.strip().lower()
                matched_item = next(
                    (i for i in st.session_state.pdf_items if i["product_number"].lower() == code),
                    None
                )

                if matched_item is None:
                    st.session_state.scan_alert = ("error", f"NOT FOUND: '{scanned_code.strip()}' does not exist in this PDF!")
                    st.session_state.pending_qty_item = None
                elif matched_item["done"]:
                    st.session_state.scan_alert = (
                        "warning",
                        f"DUPLICATE SCAN: {matched_item['make']} {matched_item['product_number']} was already scanned (Qty logged: {matched_item['actual_qty']}/{matched_item['expected_qty']})."
                    )
                    st.session_state.pending_qty_item = matched_item["id"]
                else:
                    matched_item["done"] = True
                    if matched_item["expected_qty"] > 1:
                        matched_item["actual_qty"] = matched_item["expected_qty"]
                        st.session_state.pending_qty_item = matched_item["id"]
                        st.session_state.scan_alert = (
                            "info",
                            f"MULTI-QTY ITEM: {matched_item['make']} {matched_item['product_number']} expects {matched_item['expected_qty']}. Confirm actual figure below:"
                        )
                    else:
                        matched_item["actual_qty"] = 1
                        st.session_state.pending_qty_item = None
                        st.session_state.scan_alert = (
                            "success",
                            f"MATCHED: {matched_item['make']} {matched_item['product_number']} (Qty: 1)"
                        )

        if st.session_state.scan_alert:
            level, msg = st.session_state.scan_alert
            getattr(st, level)(msg)

        if st.session_state.pending_qty_item is not None:
            target = st.session_state.pdf_items[st.session_state.pending_qty_item]
            with st.container(border=True):
                st.write(f"**Confirm Quantity for {target['make']} — {target['product_number']}** (PDF Expected: `{target['expected_qty']}`)")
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
        scanned_units = sum(item["actual_qty"] for item in st.session_state.pdf_items)
        remaining_units = max(0, total_units - scanned_units)

        m1, m2, m3 = st.columns(3)
        m1.metric("Remaining Lines", remaining_lines)
        m2.metric("Remaining Qty", remaining_units)
        m3.metric("Checked Off", f"{done_lines} / {total_lines}")

        st.progress(
            done_lines / total_lines,
            text=f"{remaining_lines} line(s) ({remaining_units} unit(s)) more required"
        )

        with st.expander("Checklist Details & Manual Tick-Off", expanded=False):
            for item in st.session_state.pdf_items:
                label = f"**{item['make']} | {item['product_number']}** — {item['description']} (Expected: {item['expected_qty']} | Actual: {item['actual_qty']})"
                checked = st.checkbox(label, value=item["done"], key=f"chk_{item['id']}")
                if checked != item["done"]:
                    item["done"] = checked
                    if checked and item["actual_qty"] == 0:
                        item["actual_qty"] = item["expected_qty"]
                    elif not checked:
                        item["actual_qty"] = 0
                    st.rerun()

        page_images, annotated_pdf_bytes = render_highlighted_pdf(
            st.session_state.pdf_bytes, st.session_state.pdf_items
        )

        col_dl1, col_dl2 = st.columns(2)
        with col_dl1:
            st.download_button(
                "Download Checked & Highlighted PDF",
                data=annotated_pdf_bytes,
                file_name=f"checked_{st.session_state.current_file}",
                mime="application/pdf",
                type="primary",
                use_container_width=True
            )
        with col_dl2:
            df_binning = pd.DataFrame(st.session_state.pdf_items)[
                ["make", "product_number", "description", "expected_qty", "actual_qty", "done"]
            ]
            st.download_button(
                "Download Report (CSV)",
                data=df_binning.to_csv(index=False).encode("utf-8"),
                file_name=f"binning_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True
            )

        st.subheader("Highlighted Document Preview")
        for idx, img_bytes in enumerate(page_images):
            page_rem = sum(1 for i in st.session_state.pdf_items if i["page"] == idx and not i["done"])
            st.image(
                img_bytes,
                caption=f"Page {idx + 1} — {page_rem} item(s) still required on this page",
                use_container_width=True
            )

# --- TAB 2: BLIND RECEIVING ---
with tab_blind:
    st.subheader("Log Received Items")

    with st.form("blind_receive_form", clear_on_submit=True):
        item_code = st.text_input("Item / Barcode / Description")
        col1, col2 = st.columns([1, 2])
        with col1:
            qty = st.number_input("Qty", min_value=1, value=1, step=1)
        with col2:
            notes = st.text_input("Condition / Notes (optional)")

        submitted = st.form_submit_button("Add Item", use_container_width=True)

        if submitted and item_code.strip():
            st.session_state.blind_items.append({
                "Item": item_code.strip(),
                "Qty": qty,
                "Notes": notes.strip(),
                "Time": datetime.now().strftime("%H:%M")
            })

    if st.session_state.blind_items:
        df_blind = pd.DataFrame(st.session_state.blind_items)
        edited_blind = st.data_editor(df_blind, num_rows="dynamic", use_container_width=True)
        st.session_state.blind_items = edited_blind.to_dict("records")

        st.download_button(
            "Download Blind List (CSV)",
            data=edited_blind.to_csv(index=False).encode("utf-8"),
            file_name=f"blind_receiving_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv",
            use_container_width=True
        )

# --- TAB 3: DELIVERED ORDERS ---
with tab_orders:
    st.subheader("Record Delivered Order")

    col_mk, col_btn = st.columns([3, 1])
    with col_mk:
        active_make = st.text_input(
            "Active Make (kept for next scans until changed)",
            value=st.session_state.current_make,
            placeholder="e.g. Toyota, Ford, Mazda"
        )
        st.session_state.current_make = active_make.strip()
    with col_btn:
        st.write("")
        st.write("")
        if st.button("Change Make", use_container_width=True):
            st.session_state.current_make = ""
            st.rerun()

    with st.form("delivered_order_form", clear_on_submit=True):
        order_num = st.text_input("Order Number")
        part_num = st.text_input("Scan or Type Part Number")
        delivery_date = st.date_input("Date", value=date.today(), format="DD/MM/YYYY")

        order_submitted = st.form_submit_button("Scan / Next", use_container_width=True)

        if order_submitted and (order_num.strip() or part_num.strip()):
            st.session_state.pending_order_scan = {
                "Order Number": order_num.strip(),
                "Make": st.session_state.current_make,
                "Part Number": part_num.strip(),
                "Date": delivery_date.strftime("%d/%m/%Y"),
                "Qty": 1
            }

    if st.session_state.pending_order_scan is not None:
        pending = st.session_state.pending_order_scan
        with st.container(border=True):
            st.info(
                f"Confirm Quantity for **{pending['Make'] or 'No Make'} — {pending['Part Number']}** "
                f"(Order: `{pending['Order Number'] or 'N/A'}`)"
            )
            confirmed_qty = st.number_input(
                "Quantity Delivered:",
                min_value=1,
                value=1,
                step=1,
                key="confirm_order_qty_input"
            )
            c_save, c_cancel = st.columns(2)
            with c_save:
                if st.button("Confirm & Save Order", type="primary", use_container_width=True):
                    pending["Qty"] = confirmed_qty
                    st.session_state.delivered_orders.append(pending)
                    st.session_state.pending_order_scan = None
                    st.rerun()
            with c_cancel:
                if st.button("Cancel", use_container_width=True):
                    st.session_state.pending_order_scan = None
                    st.rerun()

    if st.session_state.delivered_orders:
        df_orders = pd.DataFrame(st.session_state.delivered_orders)

        search = st.text_input("Search Order, Make, or Part Number", placeholder="Type to filter...")
        if search:
            mask = (
                df_orders["Order Number"].str.contains(search, case=False, na=False) |
                df_orders["Make"].str.contains(search, case=False, na=False) |
                df_orders["Part Number"].str.contains(search, case=False, na=False)
            )
            st.dataframe(df_orders[mask], use_container_width=True, hide_index=True)
        else:
            edited_orders = st.data_editor(df_orders, num_rows="dynamic", use_container_width=True)
            st.session_state.delivered_orders = edited_orders.to_dict("records")

        today_str = datetime.now().strftime("%Y%m%d")
        col_csv, col_xlsx = st.columns(2)
        with col_csv:
            st.download_button(
                "Download CSV",
                data=df_orders.to_csv(index=False).encode("utf-8"),
                file_name=f"delivered_orders_{today_str}.csv",
                mime="text/csv",
                use_container_width=True
            )
        with col_xlsx:
            st.download_button(
                "Download Excel (.xlsx)",
                data=to_excel_bytes(df_orders),
                file_name=f"delivered_orders_{today_str}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True
            )
