import streamlit as st
import pandas as pd
import os
import re
from datetime import datetime
from delivery_pdf import build_delivery_pdf
from importer import parse_uploaded_sheet, COLUMNS
from database import db_load_tracker, db_save_tracker

DB_FILE = "order_tracker.csv"
DISPLAY_COLS = [c for c in COLUMNS if c not in ("Type", "Status")]

def load_tracker():
    # Try Neon PostgreSQL first
    try:
        df = db_load_tracker(DISPLAY_COLS)
        if df is not None:
            for c in DISPLAY_COLS:
                if c not in df.columns:
                    df[c] = "1" if c in ("Qty Req", "Qty Rcv") else ""
            # Keep local CSV synced as offline backup
            df[DISPLAY_COLS].to_csv(DB_FILE, index=False)
            return df[DISPLAY_COLS]
    except Exception:
        pass

    # Fallback to local CSV if offline
    if os.path.exists(DB_FILE):
        try:
            df = pd.read_csv(DB_FILE, dtype=str).fillna("")
            if "Qty" in df.columns and "Qty Rcv" not in df.columns:
                df["Qty Rcv"], df["Qty Req"] = df["Qty"], df["Qty"]
            for c in DISPLAY_COLS:
                if c not in df.columns:
                    df[c] = "1" if c in ("Qty Req", "Qty Rcv") else ""
            return df[DISPLAY_COLS]
        except Exception:
            pass
    return pd.DataFrame(columns=DISPLAY_COLS)

def save_tracker(df):
    clean_df = df[DISPLAY_COLS].fillna("")
    # Save local backup immediately
    try:
        clean_df.to_csv(DB_FILE, index=False)
    except Exception:
        pass
    # Save to Neon PostgreSQL
    db_save_tracker(clean_df)

def add_order_record(order_num, make_str, part_num, qty, status="DELIVERED", notes="", qty_req=None):
    df = load_tracker()
    co, cp = order_num.strip().upper(), part_num.strip().upper()
    cm = make_str.strip().upper()
    today_s, now_s = datetime.now().strftime("%Y-%m-%d"), datetime.now().strftime("%d/%m/%y %H:%M")
    match = df[(df["Order#"] == co) & (df["Part#"] == cp)]
    if not match.empty:
        idx = match.index[0]
        cur_rcv = int(df.at[idx, "Qty Rcv"] or 0) + int(qty)
        df.at[idx, "Qty Rcv"] = str(cur_rcv)
        if cm:
            df.at[idx, "Make"] = cm
        df.at[idx, "Delivered"] = now_s
        if notes:
            df.at[idx, "Notes"] = notes
        save_tracker(df)
        return
    req_val = int(qty_req) if qty_req is not None else int(qty)
    rcv_val = int(qty)
    new_row = pd.DataFrame([{
        "Date": today_s, "Order#": co,
        "Make": cm, "Part#": cp,
        "Qty Req": str(req_val), "Qty Rcv": str(rcv_val),
        "Delivered": now_s, "Notes": notes.strip(),
    }])
    save_tracker(pd.concat([new_row, df], ignore_index=True))

def parse_pentana_paste(raw_text, default_part="", default_make=""):
    found = []
    det_part, det_make = default_part.strip().upper(), default_make.strip().upper()
    for line in raw_text.splitlines():
        up = line.strip().upper()
        if not up:
            continue
        m_info = re.search(r"PART\s+INFO\s*:\s*([A-Z0-9\-]+)", up)
        if m_info:
            det_part = m_info.group(1)
            continue
        m_ord = re.search(r"\b(ROJ\d{3,10}|\d{3,10}J)\b", up)
        if m_ord:
            ord_code = m_ord.group(1)
            nums = re.findall(r"\b(\d+)\b", up[m_ord.end():])
            qty_ord = int(nums[-2]) if len(nums) >= 2 else (int(nums[0]) if nums else 1)
            cm = re.search(r"\d{2}/\d{2}/\d{2}\s+\d+\s+(.+?)\s+\d+\s+\d+\s*$", line.strip())
            found.append({"Order#": ord_code, "Make": det_make, "Part#": det_part, "Qty": qty_ord, "Customer": cm.group(1).strip() if cm else ""})
    return found

def render_delivery_tab():
    df = load_tracker()
    latest_make = next((m for m in df["Make"] if str(m).strip()), "")

    for k, v in [("up_key", 0), ("imp_msg", None), ("del_pending", None), ("del_msg", None), ("active_make", latest_make)]:
        if k not in st.session_state:
            st.session_state[k] = v

    st.subheader("ROJ & ...J Order Delivery Tracker")

    m1, m2 = st.columns(2)
    m1.metric("Delivered Lines", len(df))
    m2.metric("Total Units Delivered", sum(int(x) for x in df["Qty Rcv"] if str(x).isdigit()))

    cl, cr = st.columns([1, 2.3])
    with cl:
        st.markdown("**1. Log Delivered Order & Part**")

        if st.session_state.del_msg:
            st.success(st.session_state.del_msg)
            st.session_state.del_msg = None

        pend = st.session_state.del_pending
        if pend:
            st.info(f"Order: **{pend['order']}** | Part: **{pend['part']}** | Make: **{pend['make'] or 'None'}**")
            with st.form("confirm_qty_form"):
                q_in = st.number_input("Enter Quantity:", min_value=1, value=1, step=1)
                m_in = st.text_input("Change Make (if different)", value=pend["make"], placeholder="GM, SU, HO")
                n_in = st.text_input("Notes / Customer (Optional)", value=pend["notes"])
                b1, b2 = st.columns(2)
                ok_btn = b1.form_submit_button("Confirm & Log")
                cancel_btn = b2.form_submit_button("Cancel")

            if ok_btn:
                chosen_make = m_in.strip().upper()
                st.session_state.active_make = chosen_make
                add_order_record(pend["order"], chosen_make, pend["part"], int(q_in), notes=n_in)
                st.session_state.del_pending = None
                st.session_state.del_msg = f"Logged {int(q_in)}x {chosen_make} {pend['part']} -> {pend['order']}"
                st.rerun()
            if cancel_btn:
                st.session_state.del_pending = None
                st.rerun()
        else:
            with st.form("scan_step_form", clear_on_submit=True):
                o_in = st.text_input("Order# (e.g. ROJ122028 or 22444J)")
                p_in = st.text_input("Scan or Type Part#")
                m_in = st.text_input("Make (stays same unless changed)", value=st.session_state.active_make, placeholder="GM, SU, HO")
                n_in = st.text_input("Notes / Customer (Optional)")
                next_btn = st.form_submit_button("Next -> Enter Qty")

            if next_btn:
                if not o_in.strip() or not p_in.strip():
                    st.error("Please enter both an Order# and a Part#.")
                else:
                    chosen_make = m_in.strip().upper()
                    st.session_state.active_make = chosen_make
                    st.session_state.del_pending = {
                        "order": o_in.strip().upper(),
                        "part": p_in.strip().upper(),
                        "make": chosen_make,
                        "notes": n_in.strip(),
                    }
                    st.rerun()

        with st.expander("2. Upload Older Spreadsheets (CSV / Excel)", expanded=len(df) == 0 or bool(st.session_state.imp_msg)):
            if st.session_state.imp_msg:
                st.success(st.session_state.imp_msg)
                st.session_state.imp_msg = None

            up_files = st.file_uploader("Select CSV or Excel file(s)", type=["csv", "xlsx", "xls"], accept_multiple_files=True, key=f"up_old_{st.session_state.up_key}")
            if up_files and st.button("Upload & Merge"):
                existing_keys = set(zip(df["Date"], df["Order#"], df["Part#"], df["Qty Rcv"]))
                added_cnt, dup_cnt = 0, 0
                new_frames = []
                for f in up_files:
                    imp_df = parse_uploaded_sheet(f, mark_delivered=True)
                    for _, r in imp_df.iterrows():
                        k = (r["Date"], r["Order#"], r["Part#"], r["Qty Rcv"])
                        if k in existing_keys:
                            dup_cnt += 1
                        else:
                            existing_keys.add(k)
                            row_dict = {c: r.get(c, "") for c in DISPLAY_COLS}
                            if not str(row_dict.get("Delivered", "")).strip():
                                row_dict["Delivered"] = datetime.now().strftime("%d/%m/%y %H:%M")
                            new_frames.append(row_dict)
                            added_cnt += 1
                if new_frames:
                    df = pd.concat([df, pd.DataFrame(new_frames)], ignore_index=True)
                    save_tracker(df)
                st.session_state.imp_msg = f"✅ Import Successful! Added {added_cnt} new line(s) ({dup_cnt} duplicate(s) skipped)."
                st.session_state.up_key += 1
                st.rerun()

    with cr:
        srch = st.text_input("Search Order#, Make, or Part#")

        vdf = df.copy()
        if srch.strip():
            sq = srch.strip().upper()
            vdf = vdf[vdf["Order#"].str.contains(sq, regex=False) | vdf["Part#"].str.contains(sq, regex=False) | vdf["Make"].str.contains(sq, regex=False)]

        ed = st.data_editor(
            vdf, num_rows="dynamic", use_container_width=True,
            key="del_ed",
        )
        if st.button("Save Table Changes"):
            now_s = datetime.now().strftime("%d/%m/%y %H:%M")
            for i, r in ed.iterrows():
                if not str(r["Delivered"]).strip():
                    ed.at[i, "Delivered"] = now_s
            if not srch.strip():
                df = ed
            else:
                df.update(ed)
            save_tracker(df)
            st.success("Saved!")
            st.rerun()

        ts = datetime.now().strftime("%Y%m%d_%H%M")
        d1, d2 = st.columns(2)
        d1.download_button("Download PDF", data=build_delivery_pdf(vdf, "All Orders"), file_name=f"Orders_{ts}.pdf", mime="application/pdf")
        d2.download_button("Download CSV", data=vdf.to_csv(index=False).encode("utf-8"), file_name=f"Orders_{ts}.csv", mime="text/csv")
