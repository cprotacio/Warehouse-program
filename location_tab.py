import streamlit as st
import pandas as pd
from datetime import datetime
from streamlit_qrcode_scanner import qrcode_scanner
from part_lookup import lookup_part_info, save_to_cache
from gist_sync import load_sync_state, save_sync_state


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

    # Handle pending camera closures after a successful scan
    if st.session_state.close_queue_cam:
        st.session_state.queue_cam_active = False
        st.session_state.close_queue_cam = False

    if st.session_state.close_manual_cam:
        st.session_state.manual_cam_active = False
        st.session_state.close_manual_cam = False

    # Handle pending full resets after form submissions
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
                scanned_bin = qrcode_scanner(key=f"scan_queue_bin_{st.session_state.cam_reset_idx}")
                if scanned_bin:
                    clean_bin_scan = scanned_bin.strip().upper()
                    if clean_bin_scan and clean_bin_scan != st.session_state.queue_loc_val:
                        st.session_state.queue_loc_val = clean_bin_scan
                        st.session_state.close_queue_cam = True
                        st.toast(f"Scanned Bin: {clean_bin_scan}")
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
                "Camera Scanner Target:",
                ["Scan Part# Barcode", "Scan Bin / Shelf Barcode"],
                horizontal=True,
                key=f"scan_target_{st.session_state.cam_reset_idx}"
            )

            scanned_manual = qrcode_scanner(key=f"scan_manual_{st.session_state.cam_reset_idx}")
            if scanned_manual:
                clean_manual_scan = scanned_manual.strip().upper()
                if scan_target == "Scan Part# Barcode":
                    if clean_manual_scan != st.session_state.manual_part_val:
                        st.session_state.manual_part_val = clean_manual_scan
                        if not st.session_state.manual_bin_val and clean_manual_scan in saved_locs:
                            st.session_state.manual_bin_val = saved_locs[clean_manual_scan]
                        st.session_state.close_manual_cam = True
                        st.toast(f"Scanned Part#: {clean_manual_scan}")
                        st.rerun()
                else:
                    if clean_manual_scan != st.session_state.manual_bin_val:
                        st.session_state.manual_bin_val = clean_manual_scan
                        st.session_state.close_manual_cam = True
                        st.toast(f"Scanned Bin: {clean_manual_scan}")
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
            cp = part_in.strip().upper()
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
