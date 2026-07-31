"""
Olist warehouse ETL.

Reads the 9 raw CSVs, cleans them a bit, runs data quality checks against
each one, and loads everything into a local SQLite file (warehouse.db)
along with two monitoring tables:

  - pipeline_run_log   one row per table per run: did extract/clean/load
                        succeed, how long did it take, how many rows
  - dq_check_results    one row per check per table per run: pass/warning/
                        fail, how many rows checked, how many failed

and a small KPI table (kpi_monthly) computed from the real order/payment
data, for the "KPI trends" side of the dashboard.

Run directly: python -m etl.pipeline
"""
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone

import pandas as pd

from etl import config, checks

DATE_COLS_ORDERS = [
    "order_purchase_timestamp", "order_approved_at",
    "order_delivered_carrier_date", "order_delivered_customer_date",
    "order_estimated_delivery_date",
]


def _read_raw(name):
    path = os.path.join(config.RAW_DIR, config.SOURCE_FILES[name])
    return pd.read_csv(path)


def _strip_text_cols(df):
    for col in df.columns:
        if pd.api.types.is_string_dtype(df[col]) or df[col].dtype == "object":
            df[col] = df[col].str.strip()
    return df


# ---------------------------------------------------------------------------
# clean + validate, one pair of functions per table
# ---------------------------------------------------------------------------

def clean_customers(df):
    df = _strip_text_cols(df.copy())
    df["customer_city"] = df["customer_city"].str.lower()
    return df


def validate_customers(df):
    return [
        checks.check_key_duplicates(df, "customer_id"),
        checks.check_nulls(df, "customer_id"),
        checks.check_nulls(df, "customer_zip_code_prefix"),
        checks.check_nulls(df, "customer_city"),
        checks.check_nulls(df, "customer_state"),
        checks.check_format_regex(df, "customer_id", config.ID_HEX32),
        checks.check_allowed_values(df, "customer_state", config.BRAZIL_STATES),
    ]


def clean_sellers(df):
    df = _strip_text_cols(df.copy())
    df["seller_city"] = df["seller_city"].str.lower()
    return df


def validate_sellers(df):
    return [
        checks.check_key_duplicates(df, "seller_id"),
        checks.check_nulls(df, "seller_id"),
        checks.check_format_regex(df, "seller_id", config.ID_HEX32),
        checks.check_allowed_values(df, "seller_state", config.BRAZIL_STATES),
    ]


def clean_category_translation(df):
    return _strip_text_cols(df.copy())


def validate_category_translation(df):
    return [checks.check_key_duplicates(df, "product_category_name")]


def clean_products(df):
    return _strip_text_cols(df.copy())


def validate_products(df, category_translation_df):
    return [
        checks.check_key_duplicates(df, "product_id"),
        checks.check_format_regex(df, "product_id", config.ID_HEX32),
        checks.check_nulls(df, "product_category_name",
                            note="Missing category usually means the rest of the product description is missing too."),
        checks.check_nulls(df, "product_weight_g"),
        checks.check_nulls(df, "product_length_cm"),
        checks.check_referential(
            df, "product_category_name", category_translation_df, "product_category_name",
            note="Category exists on the product but has no English translation on file.",
        ),
        checks.check_range(df, "product_weight_g", min_value=0, inclusive=False,
                            note="A handful of products are listed at 0g, which isn't physically real."),
        checks.check_outliers_iqr(df, "product_weight_g"),
    ]


def clean_orders(df):
    df = _strip_text_cols(df.copy())
    for col in DATE_COLS_ORDERS:
        df[col] = pd.to_datetime(df[col], errors="coerce")
    return df


def validate_orders(df, customers_df):
    delivered = df[df["order_status"] == "delivered"]
    checks_out = [
        checks.check_key_duplicates(df, "order_id"),
        checks.check_referential(df, "customer_id", customers_df, "customer_id"),
        checks.check_allowed_values(df, "order_status", config.ORDER_STATUSES),
        checks.check_nulls(df, "order_approved_at", informational=True,
                            note="Null for orders that were never approved (canceled/unavailable) - expected."),
        checks.check_nulls(df, "order_delivered_carrier_date", informational=True,
                            note="Null for orders that never shipped - expected."),
        checks.check_nulls(df, "order_delivered_customer_date", informational=True,
                            note="Null for orders not yet delivered - expected."),
        checks.check_conditional(
            df, (df["order_status"] == "delivered") & df["order_delivered_customer_date"].isnull(),
            "delivered order missing a delivery date", "order_delivered_customer_date",
            note="Order is marked delivered but has no delivered_customer_date - internally inconsistent.",
        ),
        checks.check_conditional(
            df, (df["order_status"] == "delivered") & df["order_approved_at"].isnull(),
            "delivered order missing approval timestamp", "order_approved_at",
        ),
        checks.check_conditional(
            df, (df["order_status"] == "delivered") & df["order_delivered_carrier_date"].isnull(),
            "delivered order missing carrier handoff date", "order_delivered_carrier_date",
        ),
    ]
    seq_bad = (
        (df["order_delivered_customer_date"] < df["order_purchase_timestamp"])
        | (df["order_delivered_carrier_date"] < df["order_approved_at"])
    ).fillna(False)
    checks_out.append(checks.check_conditional(
        df, seq_bad, "order timestamps out of sequence",
        note="A later stage (approval, carrier handoff, delivery) dated before an earlier one.",
    ))
    return checks_out


def clean_order_items(df):
    df = _strip_text_cols(df.copy())
    df["shipping_limit_date"] = pd.to_datetime(df["shipping_limit_date"], errors="coerce")
    return df


def validate_order_items(df, orders_df, products_df, sellers_df):
    return [
        checks.check_key_duplicates(df, ["order_id", "order_item_id"]),
        checks.check_referential(df, "order_id", orders_df, "order_id"),
        checks.check_referential(df, "product_id", products_df, "product_id"),
        checks.check_referential(df, "seller_id", sellers_df, "seller_id"),
        checks.check_range(df, "price", min_value=0, inclusive=False),
        checks.check_range(df, "freight_value", min_value=0, inclusive=True),
        checks.check_outliers_iqr(df, "price"),
        checks.check_outliers_iqr(df, "freight_value"),
    ]


def clean_order_payments(df):
    return _strip_text_cols(df.copy())


def validate_order_payments(df, orders_df):
    return [
        checks.check_key_duplicates(df, ["order_id", "payment_sequential"]),
        checks.check_referential(df, "order_id", orders_df, "order_id"),
        checks.check_allowed_values(
            df, "payment_type", config.PAYMENT_TYPES - {"not_defined"},
            note="'not_defined' shows up in the source data - a real, if unhelpful, category.",
        ),
        checks.check_range(df, "payment_value", min_value=0, inclusive=False,
                            note="A few payment rows are recorded at $0."),
        checks.check_outliers_iqr(df, "payment_value"),
    ]


def clean_order_reviews(df):
    df = _strip_text_cols(df.copy())
    for col in ["review_creation_date", "review_answer_timestamp"]:
        df[col] = pd.to_datetime(df[col], errors="coerce")
    return df


def validate_order_reviews(df, orders_df):
    return [
        checks.check_key_duplicates(df, "review_id",
                                     note="Same review_id shows up against more than one order - a known quirk of this dataset, not a random glitch."),
        checks.check_referential(df, "order_id", orders_df, "order_id"),
        checks.check_nulls(df, "review_comment_title", informational=True,
                            note="Most reviews just don't have a title - optional field."),
        checks.check_nulls(df, "review_comment_message", informational=True,
                            note="Most reviews don't include free-text feedback - optional field."),
        checks.check_range(df, "review_score", min_value=1, max_value=5, inclusive=True),
    ]


def clean_geolocation(df):
    df = _strip_text_cols(df.copy())
    df["geolocation_city"] = df["geolocation_city"].str.lower()
    return df


def validate_geolocation(df):
    lat_lo, lat_hi = config.BRAZIL_LAT_RANGE
    lng_lo, lng_hi = config.BRAZIL_LNG_RANGE
    out_of_bounds = (
        (df["geolocation_lat"] < lat_lo) | (df["geolocation_lat"] > lat_hi)
        | (df["geolocation_lng"] < lng_lo) | (df["geolocation_lng"] > lng_hi)
    )
    return [
        checks.check_full_row_duplicates(
            df, "geolocation",
            note="Same zip/city/state/lat/lng combination logged more than once - looks like raw geocoding data was never deduped before export.",
        ),
        checks.check_nulls(df, "geolocation_zip_code_prefix"),
        checks.check_allowed_values(df, "geolocation_state", config.BRAZIL_STATES),
        checks.check_conditional(
            df, out_of_bounds, "coordinates outside Brazil", "geolocation_lat/lng",
            note="A small number of rows geocode to somewhere outside Brazil entirely - bad geocode, not a bad zip.",
        ),
    ]


# ---------------------------------------------------------------------------
# KPIs - computed from the real, cleaned order/payment/item/review data
# ---------------------------------------------------------------------------

def compute_kpi_monthly(orders_df, items_df, payments_df, reviews_df):
    o = orders_df[["order_id", "customer_id", "order_status", "order_purchase_timestamp"]].copy()
    o["month"] = o["order_purchase_timestamp"].dt.to_period("M").astype(str)

    pay_by_order = payments_df.groupby("order_id")["payment_value"].sum().rename("order_value")
    o = o.merge(pay_by_order, on="order_id", how="left")

    rev_by_order = reviews_df.groupby("order_id")["review_score"].mean().rename("review_score")
    o = o.merge(rev_by_order, on="order_id", how="left")

    revenue_orders = o[o["order_status"] != "canceled"]

    monthly = o.groupby("month").agg(
        total_orders=("order_id", "count"),
        delivered_orders=("order_status", lambda s: (s == "delivered").sum()),
        avg_review_score=("review_score", "mean"),
    ).reset_index()

    revenue_monthly = revenue_orders.groupby("month").agg(
        revenue=("order_value", "sum"),
        priced_orders=("order_value", "count"),
    ).reset_index()

    monthly = monthly.merge(revenue_monthly, on="month", how="left")
    monthly["avg_order_value"] = (monthly["revenue"] / monthly["priced_orders"]).round(2)
    monthly["avg_review_score"] = monthly["avg_review_score"].round(2)
    monthly = monthly.drop(columns=["priced_orders"]).sort_values("month")
    return monthly


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------

def run_pipeline():
    run_id = uuid.uuid4().hex[:12]
    run_started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    conn = sqlite3.connect(config.DB_PATH)
    run_log_rows = []
    check_rows = []
    cleaned = {}

    def log_step(table_name, t0, rows_in, rows_out, status, error=""):
        run_log_rows.append({
            "run_id": run_id,
            "run_timestamp": run_started_at,
            "table_name": table_name,
            "status": status,
            "rows_extracted": rows_in,
            "rows_loaded": rows_out,
            "duration_seconds": round(time.time() - t0, 3),
            "error_message": error,
        })

    def record_checks(table_name, results):
        for r in results:
            r = dict(r)
            r["run_id"] = run_id
            r["run_timestamp"] = run_started_at
            r["table_name"] = table_name
            check_rows.append(r)

    for table_name in config.LOAD_ORDER:
        t0 = time.time()
        rows_in = 0
        try:
            raw = _read_raw(table_name)
            rows_in = len(raw)

            if table_name == "customers":
                df = clean_customers(raw)
                record_checks(table_name, validate_customers(df))
            elif table_name == "sellers":
                df = clean_sellers(raw)
                record_checks(table_name, validate_sellers(df))
            elif table_name == "category_translation":
                df = clean_category_translation(raw)
                record_checks(table_name, validate_category_translation(df))
            elif table_name == "products":
                df = clean_products(raw)
                record_checks(table_name, validate_products(df, cleaned["category_translation"]))
            elif table_name == "orders":
                df = clean_orders(raw)
                record_checks(table_name, validate_orders(df, cleaned["customers"]))
            elif table_name == "order_items":
                df = clean_order_items(raw)
                record_checks(table_name, validate_order_items(
                    df, cleaned["orders"], cleaned["products"], cleaned["sellers"]))
            elif table_name == "order_payments":
                df = clean_order_payments(raw)
                record_checks(table_name, validate_order_payments(df, cleaned["orders"]))
            elif table_name == "order_reviews":
                df = clean_order_reviews(raw)
                record_checks(table_name, validate_order_reviews(df, cleaned["orders"]))
            elif table_name == "geolocation":
                df = clean_geolocation(raw)
                record_checks(table_name, validate_geolocation(df))
            else:
                raise ValueError(f"no handler for {table_name}")

            cleaned[table_name] = df
            df.to_sql(table_name, conn, if_exists="replace", index=False)
            log_step(table_name, t0, rows_in, len(df), "Success")

        except Exception as exc:
            log_step(table_name, t0, rows_in, 0, "Failed", str(exc))

    kpi_monthly = compute_kpi_monthly(
        cleaned["orders"], cleaned["order_items"], cleaned["order_payments"], cleaned["order_reviews"]
    )
    kpi_monthly.to_sql("kpi_monthly", conn, if_exists="replace", index=False)

    run_log_df = pd.DataFrame(run_log_rows)
    check_df = pd.DataFrame(check_rows)
    run_log_df.to_sql("pipeline_run_log", conn, if_exists="append", index=False)
    check_df.to_sql("dq_check_results", conn, if_exists="append", index=False)

    conn.commit()
    conn.close()
    return run_id, run_log_df, check_df


if __name__ == "__main__":
    run_id, run_log, check_results = run_pipeline()
    print(f"run {run_id} complete")
    print(run_log[["table_name", "status", "rows_extracted", "rows_loaded", "duration_seconds"]].to_string(index=False))
    print()
    print(check_results["status"].value_counts())
