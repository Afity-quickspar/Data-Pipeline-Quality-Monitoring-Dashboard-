"""
Reusable data quality checks. Every check function returns one result dict
(or a list of them) shaped like:

    {
        "check_type": "null" | "duplicate" | "format" | "outlier" | "referential" | "custom",
        "check_name": short human label,
        "column_name": column it applies to, or None for table-level checks,
        "rows_checked": int,
        "rows_failed": int,
        "failure_pct": float,
        "status": "Pass" | "Warning" | "Fail" | "Info",
        "note": free-text context for the report,
    }

Thresholds are intentionally simple: 0% -> Pass, up to 2% -> Warning, above
that -> Fail. "Info" checks (mostly nulls on fields that are legitimately
optional, like a review comment) are excluded from that scoring on purpose -
a high null rate on an optional free-text field isn't a data quality problem.
"""


def _status(failure_pct, informational=False):
    if informational:
        return "Info"
    if failure_pct == 0:
        return "Pass"
    if failure_pct <= 2.0:
        return "Warning"
    return "Fail"


def _pct(failed, total):
    return round((failed / total) * 100, 3) if total else 0.0


def check_nulls(df, column, informational=False, note=""):
    failed = int(df[column].isnull().sum())
    total = len(df)
    pct = _pct(failed, total)
    return {
        "check_type": "null",
        "check_name": f"{column} not null",
        "column_name": column,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct, informational),
        "note": note,
    }


def check_full_row_duplicates(df, table_label, note=""):
    failed = int(df.duplicated().sum())
    total = len(df)
    pct = _pct(failed, total)
    return {
        "check_type": "duplicate",
        "check_name": f"{table_label}: exact duplicate rows",
        "column_name": None,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": note,
    }


def check_key_duplicates(df, key_columns, note=""):
    if isinstance(key_columns, str):
        key_columns = [key_columns]
    failed = int(df.duplicated(subset=key_columns, keep=False).sum())
    total = len(df)
    pct = _pct(failed, total)
    label = "+".join(key_columns)
    return {
        "check_type": "duplicate",
        "check_name": f"{label} repeated",
        "column_name": label,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": note,
    }


def check_format_regex(df, column, pattern, note=""):
    non_null = df[column].dropna()
    failed = int((~non_null.astype(str).str.match(pattern)).sum())
    total = len(non_null)
    pct = _pct(failed, total)
    return {
        "check_type": "format",
        "check_name": f"{column} matches expected pattern",
        "column_name": column,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": note,
    }


def check_allowed_values(df, column, allowed, note=""):
    non_null = df[column].dropna()
    failed = int((~non_null.isin(allowed)).sum())
    total = len(non_null)
    pct = _pct(failed, total)
    return {
        "check_type": "format",
        "check_name": f"{column} in allowed set",
        "column_name": column,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": note,
    }


def check_referential(df, fk_column, parent_df, parent_column, note=""):
    non_null = df[fk_column].dropna()
    parent_keys = set(parent_df[parent_column].dropna())
    failed = int((~non_null.isin(parent_keys)).sum())
    total = len(non_null)
    pct = _pct(failed, total)
    return {
        "check_type": "referential",
        "check_name": f"{fk_column} exists in parent table",
        "column_name": fk_column,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": note,
    }


def check_outliers_iqr(df, column, note=""):
    series = df[column].dropna()
    if series.empty:
        return {
            "check_type": "outlier", "check_name": f"{column} IQR outliers",
            "column_name": column, "rows_checked": 0, "rows_failed": 0,
            "failure_pct": 0.0, "status": "Pass", "note": note,
        }
    q1, q3 = series.quantile([0.25, 0.75])
    iqr = q3 - q1
    lower, upper = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    failed = int(((series < lower) | (series > upper)).sum())
    total = len(series)
    pct = _pct(failed, total)
    full_note = f"{note} Normal range ~[{lower:.2f}, {upper:.2f}]. Flags outliers for review, not necessarily errors."
    return {
        "check_type": "outlier",
        "check_name": f"{column} IQR outliers",
        "column_name": column,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": full_note.strip(),
    }


def check_range(df, column, min_value=None, max_value=None, inclusive=True, note=""):
    non_null = df[column].dropna()
    if inclusive:
        bad = (non_null < min_value) if min_value is not None else False
        if max_value is not None:
            bad = bad | (non_null > max_value)
    else:
        bad = (non_null <= min_value) if min_value is not None else False
        if max_value is not None:
            bad = bad | (non_null >= max_value)
    failed = int(bad.sum()) if hasattr(bad, "sum") else 0
    total = len(non_null)
    pct = _pct(failed, total)
    return {
        "check_type": "custom",
        "check_name": f"{column} within valid range",
        "column_name": column,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": note,
    }


def check_conditional(df, condition_mask, check_name, column_name=None, note=""):
    """Generic business-rule check: condition_mask is True where a row is BAD."""
    failed = int(condition_mask.sum())
    total = len(df)
    pct = _pct(failed, total)
    return {
        "check_type": "custom",
        "check_name": check_name,
        "column_name": column_name,
        "rows_checked": total,
        "rows_failed": failed,
        "failure_pct": pct,
        "status": _status(pct),
        "note": note,
    }
