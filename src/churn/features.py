"""Feature engineering shared by training, Feast and serving.

engineer() is stateless and row-wise, so it is safe to run anywhere (it is
what populates the Feast offline source and what the API runs per request).
Anything that learns from data (scaling, one-hot vocabularies) lives in the
sklearn ColumnTransformer and is fitted on the training split only.
"""
import hashlib

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder, StandardScaler

SERVICE_COLS = ["phone_service", "multiple_lines", "online_security", "online_backup",
                "device_protection", "tech_support", "streaming_tv", "streaming_movies"]


def engineer(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["tenure"] = out["tenure"].astype("int64")
    out["monthly_charges"] = out["monthly_charges"].astype("float64")
    out["total_charges"] = out["total_charges"].astype("float64")
    # Average spend per month of tenure; tenure 0 -> use 1 to avoid division by zero.
    out["avg_monthly_spend"] = (out["total_charges"] / np.maximum(out["tenure"], 1)).round(4)
    services = (out[SERVICE_COLS] == "Yes").sum(axis=1) + (out["internet_service"] != "No")
    out["num_services"] = services.astype("int64")
    return out


def build_preprocessor(numeric: list[str], categorical: list[str]) -> ColumnTransformer:
    return ColumnTransformer([
        ("num", StandardScaler(), numeric),
        # handle_unknown="ignore": an unseen category becomes all-zeros instead of crashing.
        ("cat", OneHotEncoder(handle_unknown="ignore"), categorical),
    ])


SIMULATED_PREFIX = "SIM-"


def assign_split(customer_ids: pd.Series, seed: int, train: float, validation: float) -> pd.Series:
    """Deterministic split from a seeded hash of the entity key.

    A customer's split never changes between dataset versions, so a model
    trained on version N never sees version N+1's test customers. The hash is
    independent of the label, so each class is split ~train/val/test in
    expectation (stratification is verified in tests).
    """
    def bucket(cid: str) -> float:
        # Simulated rows are perturbed copies of a real customer ("SIM-<id>"): hash the ORIGINAL id so the
        # copy lands in the same split as its source (otherwise near-duplicates leak across train/test).
        cid = cid.removeprefix(SIMULATED_PREFIX)
        digest = hashlib.sha256(f"{seed}:{cid}".encode()).hexdigest()
        return int(digest[:8], 16) / 0xFFFFFFFF

    b = customer_ids.astype(str).map(bucket)
    return pd.Series(np.where(b < train, "train", np.where(b < train + validation, "validation", "test")),
                     index=customer_ids.index)
