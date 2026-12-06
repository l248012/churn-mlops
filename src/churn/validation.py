"""Schema and data-quality checks.

The same SCHEMA validates (a) whole ingested batches in Airflow/KFP and
(b) individual API requests, so training and serving accept exactly the
same value domains.
"""
import pandas as pd

YES_NO = ["No", "Yes"]
NO_INTERNET = ["No", "No internet service", "Yes"]

# column -> ("category", allowed values) | ("number", min, max)
SCHEMA = {
    "gender": ("category", ["Female", "Male"]),
    "senior_citizen": ("category", YES_NO),
    "partner": ("category", YES_NO),
    "dependents": ("category", YES_NO),
    "tenure": ("number", 0, 120),
    "phone_service": ("category", YES_NO),
    "multiple_lines": ("category", ["No", "No phone service", "Yes"]),
    "internet_service": ("category", ["DSL", "Fiber optic", "No"]),
    "online_security": ("category", NO_INTERNET),
    "online_backup": ("category", NO_INTERNET),
    "device_protection": ("category", NO_INTERNET),
    "tech_support": ("category", NO_INTERNET),
    "streaming_tv": ("category", NO_INTERNET),
    "streaming_movies": ("category", NO_INTERNET),
    "contract": ("category", ["Month-to-month", "One year", "Two year"]),
    "paperless_billing": ("category", YES_NO),
    "payment_method": ("category", ["Bank transfer (automatic)", "Credit card (automatic)",
                                    "Electronic check", "Mailed check"]),
    "monthly_charges": ("number", 0.0, 1000.0),
    "total_charges": ("number", 0.0, 100000.0),
}

# Columns a client must send to /predict (demographics are optional: unused by the model).
REQUEST_FIELDS = [c for c in SCHEMA if c not in ("gender", "senior_citizen", "partner", "dependents")]


class DataValidationError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors[:10]))
        self.errors = errors


def validate_batch(df: pd.DataFrame, min_rows: int = 1, require_label: bool = True) -> dict:
    """Validate an ingested batch. Returns a report dict; raises on any failure."""
    errors = []
    required = ["customer_id", *SCHEMA] + (["churn"] if require_label else [])
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise DataValidationError([f"missing columns: {missing}"])
    if len(df) < min_rows:
        errors.append(f"row count {len(df)} < {min_rows}")
    if df["customer_id"].isna().any() or df["customer_id"].duplicated().any():
        errors.append("customer_id must be present and unique")
    nulls = df[required].isna().sum()
    errors += [f"{c}: {n} nulls" for c, n in nulls.items() if n]
    for col, rule in SCHEMA.items():
        s = df[col].dropna()
        if rule[0] == "category":
            bad = ~s.isin(rule[1])
            if bad.any():
                errors.append(f"{col}: {int(bad.sum())} invalid values e.g. {s[bad].iloc[0]!r}")
        else:
            num = pd.to_numeric(s, errors="coerce")
            bad = num.isna() | (num < rule[1]) | (num > rule[2])
            if bad.any():
                errors.append(f"{col}: {int(bad.sum())} non-numeric or out of [{rule[1]}, {rule[2]}]")
    if require_label and not df["churn"].isin([0, 1]).all():
        errors.append("churn must be 0/1")
    if errors:
        raise DataValidationError(errors)
    report = {"rows": int(len(df)), "columns": int(df.shape[1])}
    if require_label:
        report["churn_rate"] = round(float(df["churn"].mean()), 4)
    return report


def validate_record(record: dict) -> list[str]:
    """Validate one API request record; returns a list of errors (empty = valid)."""
    if not isinstance(record, dict):
        return ["each record must be a JSON object"]
    errors = [f"missing field: {f}" for f in REQUEST_FIELDS if f not in record]
    unknown = set(record) - set(SCHEMA) - {"customer_id"}
    if unknown:
        errors.append(f"unknown fields: {sorted(unknown)}")
    for col in REQUEST_FIELDS:
        if col not in record:
            continue
        value, rule = record[col], SCHEMA[col]
        if rule[0] == "category":
            if value not in rule[1]:
                errors.append(f"{col}: must be one of {rule[1]}")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"{col}: must be a number")
            elif not rule[1] <= value <= rule[2]:
                errors.append(f"{col}: must be between {rule[1]} and {rule[2]}")
    return errors
