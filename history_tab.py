import streamlit as st
import pandas as pd
from datetime import datetime
from database import get_conn

def _fetch_all_history():
    with get_conn() as conn:
        with conn.cursor() as cur:
            # 1. Master Parts + Saved Bin Locations
            cur.execute("""
                SELECT 
                    COALESCE(l.part_num, c.part_num) AS part_num,
                    COALESCE(c.description, '') AS description,
                    COALESCE(l.bin_loc, 'NOT ASSIGNED') AS bin_loc,
                    l.updated_at
                FROM part_locations l
                FULL OUTER JOIN parts_cache c ON l.part_num = c.part_num
                ORDER BY l.updated_at DESC NULLS LAST, part_num ASC
            """)
            loc_rows = cur.fetchall()

            # 2. All Receiving History (Both Active & Archived)
            cur.execute("""
                SELECT rcv_date, time_str, make, shipment_num, order_num, part_num, description, qty, status, archived
                FROM received_items
                ORDER BY id DESC LIMIT 500
            """)
            rcv_rows = cur.fetchall()

            # 3. All Delivery Orders
            cur.execute("""
                SELECT date_str, order_num, make, part_num, qty_req, qty_rcv, delivered_str, notes
                FROM delivery_orders
                ORDER BY id DESC LIMIT 500
            """)
            del_rows = cur.fetchall()

            # 4. Scan Audit Logs
            cur.execute("""
                SELECT timestamp, report_name, part, order_num, qty_scanned, status, destination
                FROM scan_logs
                ORDER BY id DESC LIMIT 500
            """)
            scan_rows = cur.fetchall()

            # 5. Binning Reports Summary
            cur.execute("""
                SELECT 
                    report_name,
                    COUNT(*) AS total_lines,
                    SUM(CASE WHEN qty_done >= qty_req THEN 1 ELSE 0 END) AS lines_done,
                    SUM(qty_req) AS total_units,
                    SUM(qty_done) AS units_done,
                    MAX(updated_at) AS last_updated
                FROM report_lines
                GROUP BY report_name
                ORDER BY MAX(updated_at) DESC
            """)
            rep_rows = cur.fetchall()

    df_locs = pd.DataFrame(loc_rows, columns=["Part#", "Description", "Bin Location", "Last Located"])
    if not df_locs.empty:
        df_locs["Last Located"] = pd.to_datetime(df_locs["Last Located"]).dt.strftime("%d/%m/%y %H:%M").fillna("-")

    df_rcv = pd.DataFrame(rcv_rows, columns=["Date", "Time", "Make", "Shipment#", "Order#", "Part#", "Description", "Qty", "Status", "Archived"])
    if not df_rcv.empty:
        df_rcv["Date"] = pd.to_datetime(df_rcv["Date"]).dt.strftime("%d/%m/%y")
        df_rcv["Batch"] = df_rcv["Archived"].map({True: "Archived", False: "Active"})
        df_rcv = df_rcv.drop(columns=["Archived"])

    df_del = pd.DataFrame(del_rows, columns=["Date", "Order#", "Make", "Part#", "Qty Req", "Qty Rcv", "Delivered", "Notes"])

    df_scans = pd.DataFrame(scan_rows, columns=["Timestamp", "Report", "Part#", "Order#", "Qty", "Status", "Destination"])
    if not df_scans.empty:
        df_scans["Timestamp"] = pd.to_datetime(df_scans["Timestamp"]).dt.strftime("%d/%m/%y %H:%M:%S")

    df_reps = pd.DataFrame(rep_rows, columns=["Report Name", "Total Lines", "Lines Done", "Total Units", "Units Done", "Last Updated"])
    if not df_reps.empty:
        df_reps["Last Updated"] = pd.to_datetime(df_reps["Last Updated"]).dt.strftime("%d/%m/%y %H:%M")

    return df_locs, df_rcv, df_del, df_scans, df_reps

def _filter_df(df, query):
    if df.empty or not query:
        return df
    mask = df.astype(str).apply(lambda col: col.str.contains(query, case=False, regex=False)).any(axis=1)
    return df[mask]

def render_history_tab():
    h1, h2 = st.columns([3, 1])
    h1.subheader("Master Inventory & Scan History")
    if h2.button("Refresh History", use_container_width=True):
        st.rerun()

    try:
        df_locs, df_rcv, df_del, df_scans, df_reps = _fetch_all_history()
    except Exception as e:
        st.error(f"Could not load database history: {e}")
        return

    # Top summary metrics
    m1, m2, m3, m4 = st.columns(4)
    assigned_cnt = len(df_locs[df_locs["Bin Location"] != "NOT ASSIGNED"]) if not df_locs.empty else 0
    m1.metric("Parts with Bin Locations", assigned_cnt)
    m2.metric("Total Received Records", len(df_rcv))
    m3.metric("Total Delivery Lines", len(df_del))
    m4.metric("Logged Scans", len(df_scans))

    # Universal Search Bar
    q = st.text_input(
        "Universal Search (Type Part#, Bin Location, Order#, Shipment#, or Description)",
        placeholder="e.g. 15400-RTA-003, BAY-03, ROJ122028..."
    ).strip()

    f_locs = _filter_df(df_locs, q)
    f_rcv = _filter_df(df_rcv, q)
    f_del = _filter_df(df_del, q)
    f_scans = _filter_df(df_scans, q)
    f_reps = _filter_df(df_reps, q)

    sub1, sub2, sub3, sub4 = st.tabs([
        f"Bin Locations ({len(f_locs)})",
        f"Receiving & Orders ({len(f_rcv) + len(f_del)})",
        f"Scan Audit Log ({len(f_scans)})",
        f"Binning Reports ({len(f_reps)})"
    ])

    with sub1:
        if f_locs.empty:
            st.info("No matching parts or bin locations found.")
        else:
            st.dataframe(f_locs, use_container_width=True, hide_index=True)
            st.download_button(
                "Export Master Locations CSV",
                data=f_locs.to_csv(index=False).encode("utf-8"),
                file_name=f"Master_Bin_Locations_{datetime.now().strftime('%d-%m-%Y')}.csv",
                mime="text/csv"
            )

    with sub2:
        st.markdown("**Received Parts History (Active & Archived)**")
        if f_rcv.empty:
            st.caption("No matching receiving records.")
        else:
            st.dataframe(f_rcv, use_container_width=True, hide_index=True)

        st.divider()
        st.markdown("**ROJ / ...J Order Deliveries**")
        if f_del.empty:
            st.caption("No matching delivery orders.")
        else:
            st.dataframe(f_del, use_container_width=True, hide_index=True)

    with sub3:
        if f_scans.empty:
            st.info("No scan logs recorded yet.")
        else:
            st.dataframe(f_scans, use_container_width=True, hide_index=True)
            st.download_button(
                "Export Scan Logs CSV",
                data=f_scans.to_csv(index=False).encode("utf-8"),
                file_name=f"Scan_Audit_Log_{datetime.now().strftime('%d-%m-%Y')}.csv",
                mime="text/csv"
            )

    with sub4:
        if f_reps.empty:
            st.info("No binning reports saved yet.")
        else:
            st.dataframe(f_reps, use_container_width=True, hide_index=True)
