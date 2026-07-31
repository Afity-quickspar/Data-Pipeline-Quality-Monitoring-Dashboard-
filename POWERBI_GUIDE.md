# Power BI Build Guide — Olist Warehouse Monitor

Source: `warehouse.db` (SQLite), produced by `python -m etl.pipeline`. Run the pipeline at least once before opening Power BI so the file has data in it.

## 1. Connect Power BI to SQLite

Power BI Desktop has no built-in SQLite connector, so it goes through ODBC:

1. Install the **SQLite ODBC Driver** (64-bit) — search "SQLite ODBC driver Christian Werner" or get it from `ch-werner.de/sqliteodbc`. Install the 64-bit `.exe`, matching your Power BI Desktop install.
2. Open **ODBC Data Sources (64-bit)** (Windows search). Go to the **User DSN** tab → **Add** → pick **SQLite3 ODBC Driver** → **Finish**.
3. In the driver config dialog, set **Data Source Name** to `olist_warehouse` and **Database Name** to the full path of `warehouse.db` (e.g. `C:\Users\ADITYA\OneDrive\Desktop\claude web\olist-dq-pipeline\warehouse.db`). Save.
4. In Power BI Desktop: **Get Data → ODBC** → choose the `olist_warehouse` DSN → **OK**. In the Navigator, select all 12 tables (9 business tables + `pipeline_run_log`, `dq_check_results`, `kpi_monthly`) → **Transform Data**.

## 2. Power Query cleanup

SQLite via ODBC sometimes brings dates/timestamps in as text. Check each table:
- `orders`: the 5 date columns should be Date/Time — if they loaded as text, select them → **Transform → Data Type → Date/Time**.
- `pipeline_run_log[run_timestamp]` and `dq_check_results[run_timestamp]`: same fix if needed (Date/Time or leave as text and sort by it — either works since ISO-8601 sorts correctly as text too).
- `kpi_monthly[month]` is text like `"2018-03"` on purpose — leave it as text, we'll sort it naturally since it's already zero-padded ISO order.

**Home → Close & Apply.**

## 3. Relationships

The business tables form a normal star/snowflake:

| From | To | Cardinality |
|---|---|---|
| `customers[customer_id]` | `orders[customer_id]` | 1 → * |
| `orders[order_id]` | `order_items[order_id]` | 1 → * |
| `orders[order_id]` | `order_payments[order_id]` | 1 → * |
| `orders[order_id]` | `order_reviews[order_id]` | 1 → * |
| `products[product_id]` | `order_items[product_id]` | 1 → * |
| `sellers[seller_id]` | `order_items[seller_id]` | 1 → * |
| `category_translation[product_category_name]` | `products[product_category_name]` | 1 → * |

**`pipeline_run_log`, `dq_check_results`, and `kpi_monthly` are left unrelated to the business tables** — on purpose. They're not describing the same grain (an order line) as the star schema; they're a log of what the *pipeline* did, at the *table* and *run* grain. Trying to force a relationship between "9 rows of order_status checks" and "112,650 order line items" would either be meaningless or actively wrong. Each gets its own page instead.

## 4. DAX measures

Blank measures table `_Measures` again, same as any Power BI project.

### Record counts & processing status page
```
Latest Run Timestamp = MAX(pipeline_run_log[run_timestamp])

Rows Loaded (Latest Run) =
CALCULATE(
    SUM(pipeline_run_log[rows_loaded]),
    pipeline_run_log[run_timestamp] = [Latest Run Timestamp]
)

Tables Failed (Latest Run) =
CALCULATE(
    COUNTROWS(pipeline_run_log),
    pipeline_run_log[run_timestamp] = [Latest Run Timestamp],
    pipeline_run_log[status] = "Failed"
)

Avg Duration Seconds (Latest Run) =
CALCULATE(
    AVERAGE(pipeline_run_log[duration_seconds]),
    pipeline_run_log[run_timestamp] = [Latest Run Timestamp]
)
```
Simpler and more reliable than the measures above: put a **slicer on `pipeline_run_log[run_id]`** (sorted by `run_timestamp` descending, single-select), let the person looking at the dashboard pick a run explicitly, and just use plain `SUM(rows_loaded)` / `COUNTROWS` measures filtered by that slicer. Recommended for this MVP — the `[Latest Run Timestamp]` auto-detection above is a nice-to-have, not required.

### Failed validation checks page
```
Checks Run = COUNTROWS(dq_check_results)
Checks Passed = CALCULATE(COUNTROWS(dq_check_results), dq_check_results[status] = "Pass")
Checks Warning = CALCULATE(COUNTROWS(dq_check_results), dq_check_results[status] = "Warning")
Checks Failed = CALCULATE(COUNTROWS(dq_check_results), dq_check_results[status] = "Fail")
Rows Failed Total = SUM(dq_check_results[rows_failed])
```

### KPI trends page
`kpi_monthly` is already pre-aggregated (one row per month) — no measures needed, just drag `month` onto a line chart axis (sort ascending, it's already zero-padded so text-sorts correctly) against `revenue`, `total_orders`, `avg_order_value`, `avg_review_score`.

## 5. Page layout

**Page 1 — Pipeline Overview.** Cards: `Rows Loaded (Latest Run)`, `Tables Failed (Latest Run)`, `Checks Failed`, `Checks Warning`. Bar chart: `pipeline_run_log[table_name]` axis, `rows_loaded` values (filtered to the run slicer) — record counts by table. Run slicer top of page.

**Page 2 — Data Quality Checks.** Table/matrix: `dq_check_results[table_name]`, `check_name`, `status`, `rows_checked`, `rows_failed`, `failure_pct`, `note`. Conditional formatting on `status` — same Pass/Warning/Fail/Info color rules as before (green/amber/red/gray). Add slicers for `table_name`, `status`, `check_type`.

**Page 3 — Processing Status.** Table of `pipeline_run_log` sorted by `run_timestamp` descending, conditional formatting on `status` (Success = green, Failed = red). Bar chart of `duration_seconds` by `table_name` for the selected run.

**Page 4 — KPI Trends.** Four line charts as described above, `month` on the x-axis for all. Add a text box noting Sep/Dec 2016 (pre-launch test orders) and Sep–Oct 2018 (dataset export cutoff) are real low-volume months, not a data error.

## 6. Sanity checks

- `geolocation`'s duplicate-row check should show ~26% failure — that's the single biggest number on the DQ page, and it's real (confirmed against the raw CSV, not a pipeline bug).
- `order_items[price]` and `order_items[freight_value]` outlier checks should both show as Fail (~7–11%) — genuinely wide price range in this catalog, not an error.
- Every referential check between `order_items`/`order_payments`/`order_reviews` and their parent tables should show **0 failures** — this dataset is relationally clean at the row level; the real issues are in nulls, duplicates, and outliers, not broken foreign keys (except the 13-row `products → category_translation` mismatch, which does fail).
