"""
Non-technical front end for the warehouse. Lets someone without SQL check
whether the last pipeline run went fine, browse what's actually in each
table, and look at the KPI trends - without opening Power BI or a notebook.

Run with: streamlit run streamlit_app.py
"""
import sqlite3

import pandas as pd
import streamlit as st

from etl import config
from etl.pipeline import run_pipeline

st.set_page_config(page_title="Olist Warehouse Monitor", layout="wide")

STATUS_COLORS = {
    "Pass": "#1a7f37",
    "Warning": "#9a6700",
    "Fail": "#cf222e",
    "Info": "#57606a",
    "Success": "#1a7f37",
    "Failed": "#cf222e",
}


def style_status(val):
    color = STATUS_COLORS.get(val, "#000000")
    return f"color: {color}; font-weight: 600"


@st.cache_resource
def get_conn():
    return sqlite3.connect(config.DB_PATH, check_same_thread=False)


def table_exists(conn, name):
    q = "select name from sqlite_master where type='table' and name=?"
    return conn.execute(q, (name,)).fetchone() is not None


def load_table(conn, name):
    return pd.read_sql(f"select * from {name}", conn)


conn = get_conn()

st.title("Olist Warehouse Monitor")
st.caption("ETL status, data quality checks, and KPI trends for the Olist e-commerce warehouse.")

with st.sidebar:
    st.header("Pipeline")
    if st.button("Run pipeline now", type="primary"):
        with st.spinner("Extracting, validating, and loading all 9 tables..."):
            run_id, run_log, check_results = run_pipeline()
        st.success(f"Run {run_id} complete")
        st.cache_resource.clear()
        conn = get_conn()

    st.divider()
    page = st.radio("View", ["Overview", "Data quality checks", "Processing status", "KPI trends", "Browse tables"])

if not table_exists(conn, "pipeline_run_log"):
    st.warning("No pipeline runs yet. Click **Run pipeline now** in the sidebar to load the warehouse.")
    st.stop()

run_log = load_table(conn, "pipeline_run_log")
checks_df = load_table(conn, "dq_check_results")
latest_run_id = run_log.sort_values("run_timestamp").iloc[-1]["run_id"]
latest_checks = checks_df[checks_df["run_id"] == latest_run_id]
latest_run_log = run_log[run_log["run_id"] == latest_run_id]

if page == "Overview":
    st.subheader(f"Latest run: `{latest_run_id}`")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Tables loaded", len(latest_run_log))
    c2.metric("Rows loaded", f"{latest_run_log['rows_loaded'].sum():,}")
    c3.metric("Checks passed", (latest_checks["status"] == "Pass").sum())
    c4.metric("Warnings", (latest_checks["status"] == "Warning").sum())
    c5.metric("Failed checks", (latest_checks["status"] == "Fail").sum())

    st.markdown("#### Record counts by table")
    counts = latest_run_log.set_index("table_name")["rows_loaded"]
    st.bar_chart(counts)

    st.markdown("#### Worst-offending checks (by failure %)")
    worst = latest_checks.sort_values("failure_pct", ascending=False).head(8)
    worst = worst[worst["status"].isin(["Fail", "Warning"])]
    st.dataframe(
        worst[["table_name", "check_name", "status", "rows_failed", "failure_pct"]]
        .style.map(style_status, subset=["status"]),
        use_container_width=True, hide_index=True,
    )

elif page == "Data quality checks":
    st.subheader("Data quality check results")
    tables = ["All"] + sorted(checks_df["table_name"].unique())
    statuses = ["All", "Pass", "Warning", "Fail", "Info"]
    col1, col2, col3 = st.columns([2, 2, 2])
    table_filter = col1.selectbox("Table", tables)
    status_filter = col2.selectbox("Status", statuses)
    run_filter = col3.selectbox("Run", sorted(checks_df["run_id"].unique(), reverse=True))

    view = checks_df[checks_df["run_id"] == run_filter]
    if table_filter != "All":
        view = view[view["table_name"] == table_filter]
    if status_filter != "All":
        view = view[view["status"] == status_filter]

    st.dataframe(
        view[["table_name", "check_type", "check_name", "column_name", "rows_checked",
              "rows_failed", "failure_pct", "status", "note"]]
        .sort_values(["table_name", "status"])
        .style.map(style_status, subset=["status"]),
        use_container_width=True, hide_index=True, height=600,
    )

elif page == "Processing status":
    st.subheader("Pipeline run history")
    st.dataframe(
        run_log.sort_values("run_timestamp", ascending=False)
        [["run_id", "run_timestamp", "table_name", "status", "rows_extracted", "rows_loaded", "duration_seconds", "error_message"]]
        .style.map(style_status, subset=["status"]),
        use_container_width=True, hide_index=True, height=500,
    )

    st.markdown("#### Duration by table (latest run)")
    st.bar_chart(latest_run_log.set_index("table_name")["duration_seconds"])

elif page == "KPI trends":
    st.subheader("Monthly KPI trends")
    if not table_exists(conn, "kpi_monthly"):
        st.info("Run the pipeline first to compute KPIs.")
    else:
        kpi = load_table(conn, "kpi_monthly").set_index("month")
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Orders per month**")
            st.line_chart(kpi[["total_orders", "delivered_orders"]])
        with c2:
            st.markdown("**Revenue per month ($)**")
            st.line_chart(kpi["revenue"])
        c3, c4 = st.columns(2)
        with c3:
            st.markdown("**Average order value ($)**")
            st.line_chart(kpi["avg_order_value"])
        with c4:
            st.markdown("**Average review score**")
            st.line_chart(kpi["avg_review_score"])
        st.caption("Sep 2016 and Dec 2016 are single-digit order months (pre-launch test orders); "
                   "Sep-Oct 2018 trail off toward the dataset's export cutoff. Both are real, not filtered out.")

elif page == "Browse tables":
    st.subheader("Browse warehouse tables")
    table_names = [r[0] for r in conn.execute(
        "select name from sqlite_master where type='table' and name not in "
        "('pipeline_run_log','dq_check_results') order by name"
    ).fetchall()]
    chosen = st.selectbox("Table", table_names)
    df = load_table(conn, chosen)
    st.caption(f"{len(df):,} rows x {len(df.columns)} columns")
    st.dataframe(df.head(500), use_container_width=True, height=500)
