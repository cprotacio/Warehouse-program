import streamlit as st
import pymupdf as fitz
import pandas as pd
import urllib.parse
import os
from datetime import datetime
from delivery_tab import add_order_record
from location_tab import queue_stock_for_location
from part_lookup import lookup_part_info, save_to_cache
from database import (
    load_active_receiving,
    upsert_received_item,
    sync_receiving_edits,
    archive_current_receiving,
)

LOCAL_RCV_FILE = "receiving_backup.csv"
RCV_COLS = ["Make", "Shipment#", "Order#", "Part#", "Description", "Qty", "Status", "Time", "Loc_Queued"]

def _read_local_rcv():
    if os.path.exists(LOCAL_RCV_FILE):
        try:
            df = pd.read_csv(LOCAL_RCV_FILE, dtype=str).fillna("")
            if not df.empty:
                df["Qty"] = pd.to_numeric(df["Qty"], errors="coerce").fillna(1).astype(int)
                df["Loc_Queued"] = df["Loc_Queued"].astype(str).str.lower() == "true"
                return df.to_dict("records")
        except Exception:
            pass
    return []

def _write_local_rcv(items):
    try:
        if items:
            pd.DataFrame(items)[RCV_COLS].to_csv(LOCAL_RCV_FILE, index=False)
        elif os.path.exists(LOCAL_RCV_FILE):
            os.remove(LOCAL_RCV_FILE)
    except Exception:
        pass

def build_receiving_pdf(make_name, ref_num, items):
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text(fitz.Point(35, 45), "RECEIVED BUT NO BINNING", fontsize=16, fontname="helv")
    page.insert_text(fitz.Point(35, 65), f"Date / Time: {datetime.now().strftime('%d %b %Y  %H:%M')}", fontsize=9.5, fontname="helv")
    page.insert_text(fitz.Point(35, 80), f"Make: {make_name or 'MULTI'}   |   Reference: {ref_num or 'N/A'}", fontsize=9.5, fontname="helv")

    y = 112
    for x, title in [(30, "#"), (52, "Make"), (88, "Shipment#"), (160, "Order#"), (230, "Part#"), (325, "Description"), (475, "Qty"), (505, "Status")]:
        page.insert_text(fitz.Point(x, y), title, fontsize=8.5, fontname="helv")
    page.draw_line(fitz.Point(30, y + 4), fitz.Point(565, y + 4), width=1)

    y += 19
    tot = 0
    for idx, r in enumerate(items, 1):
        if y > 785:
            page, y = doc.new_page(width=595, height=842), 45
        q = int(r.get("Qty", 1) or 1)
        tot += q
        is_del = str(r.get("Status", "")).startswith("DELIVERY")
        page.insert_text(fitz.Point(30, y), str(idx), fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(52, y), str(r.get("Make", "-"))[:4], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(88, y), str(r.get("Shipment#", "-"))[:11], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(160, y), str(r.get("Order#", "-"))[:11], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(230, y), str(r["Part#"])[:15], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(325, y), str(r.get("Description", ""))[:24], fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(480, y), str(q), fontsize=8, fontname="helv")
        page.insert_text(fitz.Point(505, y), str(r.get("Status", "RECEIVED"))[:12], fontsize=8, fontname="helv", color=(0.8, 0.45, 0) if is_del else (0, 0.5, 0))
        y += 17

    page.draw_line(fitz.Point(30, y), fitz.Point(565, y), width=1)
    page.insert_text(fitz.Point(52, y + 18), f"Total Lines: {len(items)}   |   Total Units: {tot}", fontsize=10, fontname="helv")
    out = doc.tobytes()
    doc.close()
    return out

def render_receiving_tab():
    if "pending_rcv" not in st.session_state:
        st.session_state.pending_rcv = None

    # Try Neon PostgreSQL first; fall back to local CSV backup if offline
    try:
        db_items = load_active_receiving()
        st.session_state.rcv_items = db_items
        _write_local_rcv(db_items)
    except Exception:
        if "rcv_items" not in st.session_state or not st.session_state.rcv_items:
            st.session_state.rcv_items = _read_local_rcv()

    st.subheader("Received But No Binning")
    cm, cs_num, cr, cc = st.columns([1.1, 1.6, 1.8, 0.8])
    make_in = cm.text_input("Make (Auto-detects if blank)", placeholder="e.g. HO, SU, GM")
    ship_in = cs_num.text_input("Shipment#", placeholder="e.g. SHP-10492")
    ref_in = cr.text_input("Connote / Ref (Optional)")
    if cc.button("Clear List"):
        archive_current_receiving()
        _write_local_rcv([])
        st.session_state.rcv_items = []
        st.session_state.pending_rcv = None
        st.rerun()

    cs, ct = st.columns([1, 2.5])
    with cs:
        if st.session_state.pending_rcv:
            p_data = st.session_state.pending_rcv
            st.warning(f"Scanned: **{p_data['part']}** (Make: **{p_data['make'] or 'AUTO'}**)")

            if p_data["desc"] == "UNKNOWN PART":
                q_str = urllib.parse.quote(f"{p_data['make']} {p_data['part']} part".strip())
                st.markdown(f"[Look up **{p_data['part']}** on Google](https://google.com{q_str})")

            with st.form("confirm_rcv_form"):
                rq = st.number_input("Enter Quantity:", min_value=1, value=1, step=1)
                rd = st.text_input("Part Description:", value="" if p_data["desc"] == "UNKNOWN PART" else p_data["desc"], placeholder="e.g. OIL FILTER, BRAKE PAD")
                ro = st.text_input("Include in ROJ / ...J Order# (Optional)")
                auto_loc = st.checkbox("Send to Phone Location Queue if not an order", value=True)
                b1, b2 = st.columns(2)
                ok_add = b1.form_submit_button("Confirm & Add")
                cancel_add = b2.form_submit_button("Cancel")

            if ok_add:
                cp = p_data["part"]
                det_make = p_data["make"]
                final_desc = rd.strip().upper() or "UNKNOWN PART"
                if final_desc != "UNKNOWN PART":
                    save_to_cache(cp, final_desc)

                csh_clean = ship_in.strip().upper()
                co_clean = ro.strip().upper()
                nt = datetime.now().strftime("%H:%M:%S")

                is_delivery = co_clean.startswith("ROJ") or co_clean.endswith("J")
                status_label = "DELIVERY" if is_delivery else "RECEIVED"
                queued_flag = False

                if is_delivery:
                    add_order_record(co_clean, det_make, cp, int(rq), "PENDING DELIVERY", f"{final_desc} | Ship: {csh_clean}" if csh_clean else final_desc)
                elif auto_loc:
                    queue_stock_for_location(det_make, cp, int(rq), csh_clean or co_clean)
                    queued_flag = True

                # Update local list immediately so offline mode works seamlessly
                ex = next(
                    (i for i in st.session_state.rcv_items if i["Part#"] == cp and i.get("Shipment#", "") == csh_clean and i.get("Order#", "") == co_clean),
                    None,
                )
                if ex:
                    ex["Qty"] = int(ex["Qty"]) + int(rq)
                    ex["Time"] = nt
                    ex["Description"] = final_desc
                    if queued_flag:
                        ex["Loc_Queued"] = True
                else:
                    st.session_state.rcv_items.append({
                        "Make": det_make, "Shipment#": csh_clean, "Order#": co_clean,
                        "Part#": cp, "Description": final_desc, "Qty": int(rq),
                        "Status": status_label, "Time": nt, "Loc_Queued": queued_flag,
                    })
                _write_local_rcv(st.session_state.rcv_items)

                # Push to Neon PostgreSQL (fails silently if offline)
                upsert_received_item(
                    det_make, csh_clean, co_clean, cp, final_desc,
                    int(rq), status_label, nt, queued_flag
                )
                st.session_state.pending_rcv = None
                st.rerun()

            if cancel_add:
                st.session_state.pending_rcv = None
                st.rerun()
        else:
            with st.form("blind_scan_only", clear_on_submit=True):
                rp = st.text_input("Scan Barcode or Type Part#")
                scan_btn = st.form_submit_button("Next -> Enter Qty")

            if scan_btn and rp.strip():
                cp = rp.strip().upper()
                det_make, det_desc = lookup_part_info(cp, make_in)
                st.session_state.pending_rcv = {"part": cp, "make": det_make, "desc": det_desc}
                st.rerun()

    with ct:
        if st.session_state.rcv_items:
            df = pd.DataFrame(st.session_state.rcv_items)
            if "Loc_Queued" not in df.columns:
                df["Loc_Queued"] = False
            df["Qty"] = pd.to_numeric(df["Qty"], errors="coerce").fillna(1).astype(int)

            edf = st.data_editor(
                df,
                num_rows="dynamic",
                use_container_width=True,
                column_config={
                    "Qty": st.column_config.NumberColumn("Qty", min_value=1, step=1, required=True),
                    "Loc_Queued": st.column_config.CheckboxColumn("Sent to Phone?", default=False),
                },
                key="rcv_ed",
            )
            edf["Qty"] = pd.to_numeric(edf["Qty"], errors="coerce").fillna(1).astype(int)
            live_records = edf.to_dict("records")

            del_cnt = len(edf[edf["Status"].astype(str) == "DELIVERY"])
            st.info(f"**{len(edf)} lines** ({int(edf['Qty'].sum())} total units) — **{del_cnt} Sent to Delivery** | **{len(edf) - del_cnt} Received**")

            b_save, b_loc, d1, d2 = st.columns(4)
            if b_save.button("Save Edits"):
                for rec in live_records:
                    if rec.get("Part#") and rec.get("Description") and rec["Description"] != "UNKNOWN PART":
                        save_to_cache(rec["Part#"], rec["Description"])
                _write_local_rcv(live_records)
                sync_receiving_edits(live_records)
                st.session_state.rcv_items = live_records
                st.success("Changes saved!")
                st.rerun()

            if b_loc.button("Send Stock to Phone"):
                sent_now = 0
                for rec in live_records:
                    is_del = str(rec.get("Status", "")).upper().startswith("DELIVERY")
                    if not is_del and not rec.get("Loc_Queued"):
                        queue_stock_for_location(
                            rec.get("Make", ""),
                            rec["Part#"],
                            int(rec.get("Qty", 1)),
                            rec.get("Shipment#") or rec.get("Order#", "")
                        )
                        rec["Loc_Queued"] = True
                        sent_now += 1
                _write_local_rcv(live_records)
                sync_receiving_edits(live_records)
                st.session_state.rcv_items = live_records
                if sent_now:
                    st.success(f"Sent {sent_now} item(s) to Phone Location Queue!")
                else:
                    st.info("All non-order rows were already sent to the phone queue.")
                st.rerun()

            today_str = datetime.now().strftime("%d-%m-%Y")
            sref = "_".join(filter(None, [
                "".join(c for c in make_in.upper() if c.isalnum()),
                "".join(c for c in ship_in.upper() if c.isalnum() or c in ("-", "_")),
                today_str,
            ]))
            d1.download_button("Download PDF", data=build_receiving_pdf(make_in.strip().upper(), ref_in, live_records), file_name=f"Received_No_Binning_{sref}.pdf", mime="application/pdf")
            d2.download_button("Download Excel (CSV)", data=edf.to_csv(index=False).encode("utf-8"), file_name=f"Received_No_Binning_{sref}.csv", mime="text/csv")
        else:
            st.write("Scan a barcode on the left to enter its quantity, description, and optional **ROJ** / **...J** order number.")
