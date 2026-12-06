"""Data ingestion: download the pinned raw file, verify its checksum and
convert the vendor schema into the project's snake_case schema."""
import hashlib
import os
import shutil
import urllib.request
from pathlib import Path

import pandas as pd

# Vendor column -> project column. Anything not listed is rejected by validation.
COLUMN_MAP = {
    "customerID": "customer_id", "gender": "gender", "SeniorCitizen": "senior_citizen",
    "Partner": "partner", "Dependents": "dependents", "tenure": "tenure",
    "PhoneService": "phone_service", "MultipleLines": "multiple_lines",
    "InternetService": "internet_service", "OnlineSecurity": "online_security",
    "OnlineBackup": "online_backup", "DeviceProtection": "device_protection",
    "TechSupport": "tech_support", "StreamingTV": "streaming_tv",
    "StreamingMovies": "streaming_movies", "Contract": "contract",
    "PaperlessBilling": "paperless_billing", "PaymentMethod": "payment_method",
    "MonthlyCharges": "monthly_charges", "TotalCharges": "total_charges", "Churn": "churn",
}


def sha256_of(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: str | Path, expected_sha256: str | None = None) -> Path:
    """Download url to dest; fail loudly if the bytes differ from the pinned checksum."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not url.startswith("https://"):
        raise ValueError("only https sources are allowed")
    # scheme checked above
    urllib.request.urlretrieve(url, dest)  # nosec B310
    actual = sha256_of(dest)
    if expected_sha256 and actual != expected_sha256:
        dest.unlink()
        raise ValueError(f"checksum mismatch: expected {expected_sha256}, got {actual}")
    return dest


def _s3():
    """S3 client. S3_ENDPOINT_URL points it at an S3-compatible store (e.g. DagsHub storage).
    S3_ACCESS_KEY_ID/S3_SECRET_ACCESS_KEY are used when set (kept separate from real AWS
    credentials); otherwise boto3's normal AWS credential chain (role, profile) applies."""
    import boto3
    kwargs = {"endpoint_url": os.environ.get("S3_ENDPOINT_URL") or None}
    if os.environ.get("S3_ACCESS_KEY_ID"):
        kwargs.update(aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"])
    return boto3.client("s3", **kwargs)


def fetch(uri: str, dest: str | Path) -> Path:
    """Copy https://, s3://bucket/key or a local path to dest (shared by Airflow and KFP)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if uri.startswith("https://"):
        return download(uri, dest)
    if uri.startswith("s3://"):
        bucket, key = uri[5:].split("/", 1)
        _s3().download_file(bucket, key, str(dest))
        return dest
    shutil.copy(uri.removeprefix("file://"), dest)
    return dest


def upload(path: str | Path, uri: str) -> str:
    if not uri.startswith("s3://"):
        raise ValueError("upload target must be s3://bucket/key")
    bucket, key = uri[5:].split("/", 1)
    _s3().upload_file(str(path), bucket, key)
    return uri


def standardize(raw: pd.DataFrame, snapshot_timestamp: str) -> pd.DataFrame:
    """Rename columns, fix types and add the constructed event timestamp.

    TotalCharges is blank only for brand-new customers (tenure 0): nothing has
    been billed yet, so 0.0 is the correct value rather than an imputation.
    """
    df = raw.rename(columns=COLUMN_MAP).copy()
    df["total_charges"] = pd.to_numeric(df["total_charges"].replace(r"^\s*$", "0", regex=True),
                                        errors="coerce")
    df["senior_citizen"] = df["senior_citizen"].map({0: "No", 1: "Yes"}).fillna(df["senior_citizen"])
    df["churn"] = df["churn"].map({"Yes": 1, "No": 0})
    # Constructed timestamp: the IBM snapshot has none. Labelled as simulated in docs.
    df["event_timestamp"] = pd.Timestamp(snapshot_timestamp)
    return df


def load_raw(path: str | Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype={"customerID": str, "TotalCharges": str})


def md5_of(path) -> str:
    """Same hash DVC records in .dvc files, linking a run to a DVC data version."""
    h = hashlib.md5(usedforsecurity=False)  # content fingerprint (matches DVC), not security
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_dataset(raw_csv, params: dict) -> pd.DataFrame:
    """Raw vendor CSV -> project schema. An extra (simulated, labelled) batch already in
    project schema is appended when CHURN_EXTRA_DATA points to it."""
    df = standardize(load_raw(raw_csv), params["data"]["snapshot_timestamp"])
    extra = os.environ.get("CHURN_EXTRA_DATA")
    if extra and Path(extra).exists():
        add = pd.read_csv(extra, dtype={"customer_id": str})
        add["event_timestamp"] = pd.to_datetime(add["event_timestamp"], utc=True)
        df["event_timestamp"] = pd.to_datetime(df["event_timestamp"], utc=True)
        df = pd.concat([df, add[df.columns]], ignore_index=True)
    return df
