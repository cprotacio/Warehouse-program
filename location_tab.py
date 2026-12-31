import re
import streamlit as st
import pandas as pd
from datetime import datetime
from PIL import Image, ImageOps
import zxingcpp
from streamlit_qrcode_scanner import qrcode_scanner
from part_lookup import lookup_part_info, save_to_cache
from gist_sync import load_sync_state, save_sync_state


def clean_oem_part_barcode(raw_codes):
    """
    Takes a single string or a list of scanned strings from an OEM label
    (GM, BMW, Audi, Honda, Subaru, Isuzu) and extracts the clean Part#.
    """
    if isinstance(raw_codes, str):
        codes = [raw_codes]
    else:
        codes = list(raw_codes)

    cleaned_candidates = []
    for raw in codes:
        val = raw.strip().upper()
        if not val:
            continue

        # Handle VAG / BMW / GS1 composite DataMatrix strings (often separated by spaces, RS, or GS chars)
        tokens = re.split(r"[\s\x1d\x1e\x04]+", val)
        for tok in tokens:
            # Skip obvious Qty (Q1), Serial (S...), or Batch (1T...) AIAG tags when multiple barcodes exist
            if len(codes) > 1 and re.match(r"^(Q\d+|S[A-Z0-9]+|1T[A-Z0-9]+|3S[A-Z0-9]+)$", tok):
                continue

            # Strip standard AIAG / GM / Isuzu / Honda part prefixes: "1P" or leading "P" before alphanumeric
            tok_clean = re.sub(r"^(1P|P)(?=[A-Z0-9]{5,})", "", tok)
            cleaned_candidates.append(tok_clean)

    # Prefer candidates that look like real part numbers (at least 5 chars, has digits)
    for cand in cleaned_candidates:
        if len(cand) >= 5 and any(ch.isdigit() for ch in cand):
            return cand

    return cleaned_candidates[0] if cleaned_candidates else ""


def decode_photo_barcodes(uploaded_photo):
    """Decodes all 1D/2D barcodes (DataMatrix, Code128, Code39, QR) from a high-res photo."""
    img = Image.open(uploaded_photo)
    img = ImageOps.exif_transpose(img)  # Fix mobile rotation
    results = zxingcpp.read_barcodes(img)

    # Retry with grayscale + autocontrast if glare/low-contrast hid the barcode
    if not results:
        gray = ImageOps.autocontrast(img.convert("L"))
        results = zxingcpp.read_barcodes(gray)

    return [r.text for r in results if r.text]


def queue_stock_for_location(make_code, part_num, qty, order_ref=""):
    """Called by Tab 1 / Tab 2 to push non-order stock to the mobile put-away queue."""
    state, _ = load_sync_state()
    clean_part = part_num.strip().upper()
    state["queue"].append({
        "id": f"{clean_part}_{datetime.now().strftime('%H%M%S%f')}",
        "Make": make_code,
        "Part#": clean_part,
        "Qty": int(qty),
        "Ref": order_ref,
        "Suggested_Loc": state["locations"].get(clean_part, ""),
        "Added": datetime.now().strftime("%H:%M"),
    })
    save_sync_state(state)


def render_location_tab():
    # --- 1. SAFE STATE INITIALIZATION & PENDING RESETS (MUST BE BEFORE ANY WIDGETS) ---
    defaults = {
        "loc_completed": [],
        "cam_reset_idx": 0,
        "queue_loc_val": "",
        "last_selected_queue_id": None,
        "manual_part_val": "",
        "manual_bin_val": "",
        "queue_cam_active": False,
        "manual_cam_active": False,
        "reset_queue_state": False,
        "reset_manual_state": False,
        "close_queue_cam": False,
        "close_manual_cam": False,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

    if st.session_state.close_queue_cam:
        st.session_state.queue_cam_active = False
        st.session_state.close_queue_cam = False

    if st.session_state.close_manual_cam:
        st.session_state.manual_cam_active = False
        st.session_state.close_manual_cam = False

    if st.session_state.reset_queue_state:
        st.session_state.queue_loc_val = ""
        st.session_state.last_selected_queue_id = None
        st.session_state.queue_cam_active = False
        st.session_state.cam_reset_idx += 1
        st.session_state.reset_queue_state = False

    if st.session_state.reset_manual_state:
        st.session_state.manual_part_val = ""
        st.session_state.manual_bin_val = ""
        st.session_state.manual_cam_active = False
        st.session_state.cam_reset_idx += 1
        st.session_state.reset_manual_state = False

    # --- 2. UI RENDERING ---
    h1, h2 = st.columns([3, 1])
    h1.subheader("Mobile Location Allocation (Cloud Sync)")
    if h2.button("Refresh Queue", use_container_width=True):
        st.rerun()

    state, online = load_sync_state()
    saved_locs = state["locations"]
    queue = state["queue"]

    if online:
        st.caption("Cloud Sync: Connected to Secret Gist")
    else:
        st.caption("Cloud Sync: Offline / Local Mode (check Secrets to enable sync)")

    # 1. Queue sent automatically from Tab 1 / Tab 2
    if queue:
        st.info(f"**{len(queue)} non-order item(s)** waiting to be located:")
        options = {f"{item['Part#']} (Qty: {item['Qty']})": item for item in queue}
        selected_label = st.selectbox("Select part in hand:", list(options.keys()))
        sel_item = options[selected_label]

        if sel_item["id"] != st.session_state.last_selected_queue_id:
            st.session_state.last_selected_queue_id = sel_item["id"]
            st.session_state.queue_loc_val = sel_item.get("Suggested_Loc", "")

        # Camera stays OFF until user taps the toggle
        with st.container(border=True):
            cam_on = st.toggle("Open Camera to Scan Bin Barcode", key="queue_cam_active")
            if cam_on:
                q_mode = st.radio(
                    "Scanner Mode:",
                    ["Live Video", "Snap Photo (High-Res)"],
                    horizontal=True,
                    key=f"q_mode_{st.session_state.cam_reset_idx}"
                )
                scanned_bin = ""
                if q_mode == "Live Video":
                    raw_scan = qrcode_scanner(key=f"scan_queue_bin_{st.session_state.cam_reset_idx}")
                    if raw_scan:
                        scanned_bin = raw_scan.strip().upper()
                else:
                    photo = st.camera_input("Take photo of Bin barcode", key=f"photo_q_bin_{st.session_state.cam_reset_idx}")
                    if photo:
                        found = decode_photo_barcodes(photo)
                        if found:
                            scanned_bin = found[0].strip().upper()
                        else:
                            st.warning("No barcode detected in photo — try getting closer or reducing glare.")

                if scanned_bin and scanned_bin != st.session_state.queue_loc_val:
                    st.session_state.queue_loc_val = scanned_bin
                    st.session_state.close_queue_cam = True
                    st.toast(f"Scanned Bin: {scanned_bin}")
                    st.rerun()

        with st.form("queue_loc_form"):
            loc_val = st.text_input(
                "Assign Bin / Shelf Location:",
                key="queue_loc_val",
                placeholder="e.g. BAY-03 / B2"
            )
            qty_val = st.number_input(
                "Qty Located:",
                min_value=1,
                value=int(sel_item["Qty"]),
                step=1
            )
            c1, c2 = st.columns(2)
            save_btn = c1.form_submit_button("Confirm Location", type="primary", use_container_width=True)
            skip_btn = c2.form_submit_button("Remove from Queue", use_container_width=True)

        if save_btn:
            clean_loc = loc_val.strip().upper()
            if not clean_loc:
                st.error("Scan or enter a Bin / Shelf Location first.")
            else:
                cp = sel_item["Part#"]
                state["locations"][cp] = clean_loc
                state["queue"] = [q for q in queue if q["id"] != sel_item["id"]]
                synced = save_sync_state(state)

                _, desc = lookup_part_info(cp, sel_item.get("Make", ""))
                st.session_state.loc_completed.insert(0, {
                    "Time": datetime.now().strftime("%H:%M"),
                    "Make": sel_item.get("Make", ""),
                    "Part#": cp,
                    "Description": desc,
                    "Qty": int(qty_val),
                    "Location": clean_loc,
                    "Synced": "Yes" if synced else "Local",
                })

                st.session_state.reset_queue_state = True
                st.toast(f"Located {cp} (x{int(qty_val)}) -> {clean_loc}")
                st.rerun()

        if skip_btn:
            state["queue"] = [q for q in queue if q["id"] != sel_item["id"]]
            save_sync_state(state)
            st.session_state.reset_queue_state = True
            st.rerun()

    # 2. Manual / Live camera scan for any extra part
    with st.expander("Scan / Enter Another Part Manually", expanded=not bool(queue)):
        manual_cam_on = st.toggle("Open Camera to Scan Barcode", key="manual_cam_active")

        if manual_cam_on:
            scan_target = st.radio(
                "1. What are you scanning?",
                ["Scan Part# Barcode", "Scan Bin / Shelf Barcode"],
                horizontal=True,
                key=f"scan_target_{st.session_state.cam_reset_idx}"
            )
            scan_mode = st.radio(
                "2. Camera Mode:",
                ["Snap Photo (Best for OEM / Tiny Labels)", "Live Video (Fast)"],
                horizontal=True,
                key=f"scan_mode_{st.session_state.cam_reset_idx}"
            )

            raw_results = []
            if scan_mode == "Live Video (Fast)":
                scanned_manual = qrcode_scanner(key=f"scan_manual_{st.session_state.cam_reset_idx}")
                if scanned_manual:
                    raw_results = [scanned_manual]
            else:
                photo_manual = st.camera_input(
                    "Take clear photo of OEM / Bin label",
                    key=f"photo_manual_{st.session_state.cam_reset_idx}"
                )
                if photo_manual:
                    raw_results = decode_photo_barcodes(photo_manual)
                    if not raw_results:
                        st.warning("No barcode detected — hold steady, fill the frame, and avoid light glare.")

            if raw_results:
                if scan_target == "Scan Part# Barcode":
                    clean_manual_scan = clean_oem_part_barcode(raw_results)
                    if clean_manual_scan and clean_manual_scan != st.session_state.manual_part_val:
                        st.session_state.manual_part_val = clean_manual_scan
                        if not st.session_state.manual_bin_val and clean_manual_scan in saved_locs:
                            st.session_state.manual_bin_val = saved_locs[clean_manual_scan]
                        st.session_state.close_manual_cam = True
                        st.toast(f"Scanned Part#: {clean_manual_scan}")
                        st.rerun()
                else:
                    clean_bin_scan = raw_results[0].strip().upper()
                    if clean_bin_scan and clean_bin_scan != st.session_state.manual_bin_val:
                        st.session_state.manual_bin_val = clean_bin_scan
                        st.session_state.close_manual_cam = True
                        st.toast(f"Scanned Bin: {clean_bin_scan}")
                        st.rerun()

        with st.form("manual_loc_form"):
            part_in = st.text_input(
                "Part# (Auto-filled if scanned)",
                key="manual_part_val",
                placeholder="e.g. 15400-RTA-003"
            )
            bin_in = st.text_input(
                "Bin / Shelf Location",
                key="manual_bin_val",
                placeholder="Leave blank if already saved"
            )
            c_q, c_m = st.columns(2)
            qty_in = c_q.number_input("Qty", min_value=1, value=1, step=1)
            make_in = c_m.text_input("Make (Optional)", placeholder="Auto")
            sub = st.form_submit_button("Allocate Location", type="primary", use_container_width=True)

        if sub:
            cp = clean_oem_part_barcode(part_in)
            if not cp:
                st.error("Scan or enter a Part# first.")
            else:
                det_make, det_desc = lookup_part_info(cp, make_in)
                chosen_bin = bin_in.strip().upper() or saved_locs.get(cp, "")
                if not chosen_bin:
                    st.error(f"No saved location for **{cp}** — scan or enter a Bin / Shelf Location above.")
                else:
                    state["locations"][cp] = chosen_bin
                    synced = save_sync_state(state)
                    if det_desc != "UNKNOWN PART":
                        save_to_cache(cp, det_desc)

                    st.session_state.loc_completed.insert(0, {
                        "Time": datetime.now().strftime("%H:%M"),
                        "Make": det_make,
                        "Part#": cp,
                        "Description": det_desc,
                        "Qty": int(qty_in),
                        "Location": chosen_bin,
                        "Synced": "Yes" if synced else "Local",
                    })

                    st.session_state.reset_manual_state = True
                    st.toast(f"Located {cp} (x{int(qty_in)}) -> {chosen_bin}")
                    st.rerun()

    # 3. Completed put-away summary & CSV download
    if st.session_state.loc_completed:
        st.divider()
        st.subheader("Allocated This Session")
        df = pd.DataFrame(st.session_state.loc_completed)
        edf = st.data_editor(df, num_rows="dynamic", use_container_width=True, key="loc_ed")

        b1, b2 = st.columns(2)
        today_str = datetime.now().strftime("%d-%m-%Y")
        b1.download_button(
            "Download Locations CSV",
            data=edf.to_csv(index=False).encode("utf-8"),
            file_name=f"Allocated_Locations_{today_str}.csv",
            mime="text/csv",
            use_container_width=True,
        )
        if b2.button("Clear Allocated List", use_container_width=True):
            st.session_state.loc_completed = []
            st.rerun()
