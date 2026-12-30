import streamlit as st
import pandas as pd
import numpy as np
import os
import re
from datetime import datetime
from PIL import Image, ImageOps
from part_lookup import lookup_part_info, save_to_cache
from gist_sync import load_sync_state, save_sync_state

try:
    from pyzbar.pyzbar import decode as _pyzbar_decode
except ImportError:
    _pyzbar_decode = None

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import easyocr
except ImportError:
    easyocr = None

PHOTO_DIR = "bin_photos"

@st.cache_resource
def _get_ocr_reader():
    if easyocr is None:
        return None
    return easyocr.Reader(["en"], gpu=False)

def _read_camera_label(uploaded_img, mode="bin"):
    """Downscales phone photos to prevent OOM crashes, then reads barcode or EasyOCR text."""
    if uploaded_img is None:
        return "", ""

    try:
        img = ImageOps.exif_transpose(Image.open(uploaded_img)).convert("RGB")
        img.thumbnail((1000, 1000))
        img_np = np.array(img)

        # 1A. Fast barcode check via pyzbar (if installed)
        if _pyzbar_decode is not None:
            barcodes = _pyzbar_decode(img)
            if barcodes:
                return barcodes[0].data.decode("utf-8").strip().upper(), "Barcode"

        # 1B. Built-in OpenCV barcode check
        if cv2 is not None and hasattr(cv2, "barcode_BarcodeDetector"):
            detector = cv2.barcode_BarcodeDetector()
            ok, decoded_info, _, _ = detector.detectAndDecode(img_np)
            if ok and decoded_info:
                for code in decoded_info:
                    if code.strip():
                        return code.strip().upper(), "Barcode"

        # 2. EasyOCR fallback for plain-text shelf/part labels
        reader = _get_ocr_reader()
        if reader is None:
            return "", ""

        results = reader.readtext(img_np, detail=0)
        if not results:
            return "", ""

        cleaned = [re.sub(r"[^A-Z0-9\-/ ]", "", r.upper()).strip() for r in results]
        cleaned = [c for c in cleaned if len(c) >= 2]
        if not cleaned:
            return "", ""

        if mode == "bin":
            bin_candidates = [c for c in cleaned if any(ch.isdigit() for ch in c)]
            best = bin_candidates[0] if bin_candidates else cleaned[0]
            return best, "OCR Text"

        best = max(cleaned, key=len)
        return best, "OCR Text"
    except Exception as e:
        st.warning(f"Photo scan skipped ({e}) — type the code manually below.")
        return "", ""

def queue_stock_for_location(make_code, part_num, qty, order_ref=""):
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
    if "loc_completed" not in st.session_state:
        st.session_state.loc_completed = list()
    if "cam_reset_idx" not in st.session_state:
        st.session_state.cam_reset_idx = 0

    os.makedirs(PHOTO_DIR, exist_ok=True)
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

    # 1. Queue sent automatically from Tab 1 / Tab 2 (non-order stock)
    if queue:
        st.info(f"**{len(queue)} non-order item(s)** waiting to be located:")
        options = {f"{item['Part#']} (Qty: {item['Qty']})": item for item in queue}
        selected_label = st.selectbox("Select part in hand:", list(options.keys()))
        sel_item = options[selected_label]

        cam_bin = st.file_uploader(
            "Take Photo of Shelf / Bin Label (Reads Barcode or Text)",
            type=["jpg", "jpeg", "png", "webp"],
            key=f"photo_queue_bin_{st.session_state.cam_reset_idx}"
        )
        detected_bin = ""
        if cam_bin is not None:
            detected_bin, detect_src = _read_camera_label(cam_bin, mode="bin")
            if detected_bin:
                st.success(f"Detected via {detect_src}: **{detected_bin}**")
            else:
                st.warning("Could not read text from photo — type the bin code below.")

        default_bin = detected_bin or sel_item.get("Suggested_Loc", "")

        with st.form("queue_loc_form", clear_on_submit=True):
            loc_val = st.text_input(
                "Assign Bin / Shelf Location:",
                value=default_bin,
                placeholder="e.g. BAY-03 / B2"
            )
            qty_val = st.number_input("Qty Located:", min_value=1, value=int(sel_item["Qty"]), step=1)
            c1, c2 = st.columns(2)
            save_btn = c1.form_submit_button("Confirm Location", use_container_width=True)
            skip_btn = c2.form_submit_button("Remove from Queue", use_container_width=True)

        if save_btn:
            clean_loc = loc_val.strip().upper()
            if not clean_loc:
                st.error("Enter or scan a Bin / Shelf Location first.")
            else:
                cp = sel_item["Part#"]
                state["locations"][cp] = clean_loc
                state["queue"] = [q for q in queue if q["id"] != sel_item["id"]]
                synced = save_sync_state(state)

                if cam_bin is not None:
                    safe_bin = re.sub(r"[^A-Z0-9\-]", "_", clean_loc)
                    photo_path = os.path.join(PHOTO_DIR, f"{cp}_{safe_bin}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg")
                    with open(photo_path, "wb") as f:
                        f.write(cam_bin.getvalue())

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
                st.session_state.cam_reset_idx += 1
                st.success(f"Located **{cp}** (x{int(qty_val)}) -> **{clean_loc}**")
                st.rerun()

        if skip_btn:
            state["queue"] = [q for q in queue if q["id"] != sel_item["id"]]
            save_sync_state(state)
            st.session_state.cam_reset_idx += 1
            st.rerun()

    # 2. Manual / Native Camera Scan for any extra part
    with st.expander("Scan / Enter Another Part Manually", expanded=not bool(queue)):
        cam_part = st.file_uploader(
            "Take Photo of Part Label (Reads Barcode or Text)",
            type=["jpg", "jpeg", "png", "webp"],
            key=f"photo_manual_part_{st.session_state.cam_reset_idx}"
        )
        detected_part = ""
        if cam_part is not None:
            detected_part, part_src = _read_camera_label(cam_part, mode="part")
            if detected_part:
                st.caption(f"Detected Part# via {part_src}: **{detected_part}**")

        with st.form("manual_loc_form", clear_on_submit=True):
            part_in = st.text_input("Part# (Auto-filled if scanned)", value=detected_part, placeholder="e.g. 15400-RTA-003")
            bin_in = st.text_input("Bin / Shelf Location", placeholder="Leave blank if already saved")
            c_q, c_m = st.columns(2)
            qty_in = c_q.number_input("Qty", min_value=1, value=1, step=1)
            make_in = c_m.text_input("Make (Optional)", placeholder="Auto")
            sub = st.form_submit_button("Allocate Location", use_container_width=True)

        if sub and part_in.strip():
            cp = part_in.strip().upper()
            det_make, det_desc = lookup_part_info(cp, make_in)
            chosen_bin = bin_in.strip().upper() or saved_locs.get(cp, "")
            if not chosen_bin:
                st.error(f"No saved location for **{cp}** — enter a Bin / Shelf Location above.")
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
                st.session_state.cam_reset_idx += 1
                st.success(f"Located **{cp}** (x{int(qty_in)}) -> **{chosen_bin}**")
                st.rerun()

    # 3. Completed put-away summary & download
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
            st.session_state.loc_completed = list()
            st.rerun()
