"""Thin helpers around Feast: write the offline source, apply definitions,
retrieve historical (training) and online (serving) features."""
import importlib.util
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from churn.config import REPO_ROOT

DEFINITIONS = REPO_ROOT / "feature_store" / "feature_repo"
FEATURE_SERVICE = "churn_model_v1"


def prepare_repo(workdir: str | Path | None = None) -> Path:
    """Copy definitions to a writable working directory (pods run as non-root).

    Without workdir the checked-in repo is used directly; generated files go
    to its git-ignored data/ folder.
    """
    if workdir is None:
        repo = DEFINITIONS
    else:
        repo = Path(workdir)
        repo.mkdir(parents=True, exist_ok=True)
        for name in ("feature_store.yaml", "features.py"):
            shutil.copy(DEFINITIONS / name, repo / name)
    (repo / "data").mkdir(exist_ok=True)
    return repo


def _definitions(repo: Path):
    spec = importlib.util.spec_from_file_location("churn_feature_definitions", repo / "features.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def store(repo: Path):
    from feast import FeatureStore
    return FeatureStore(repo_path=str(repo))


def write_offline_source(features_df: pd.DataFrame, repo: Path) -> Path:
    """Write entity key + timestamp + features (never the label or demographics)."""
    defs = _definitions(repo)
    cols = ["customer_id", "event_timestamp"] + [n for n, _ in defs.NUMERIC] + defs.CATEGORICAL
    out = repo / "data" / "customer_features.parquet"
    df = features_df[cols].copy()
    df["event_timestamp"] = pd.to_datetime(df["event_timestamp"], utc=True)
    df.to_parquet(out, index=False)
    return out


def apply(repo: Path):
    defs = _definitions(repo)
    fs = store(repo)
    fs.apply([defs.customer, defs.customer_source, defs.customer_features, defs.churn_model_v1])
    return fs


def historical_features(fs, entity_df: pd.DataFrame) -> pd.DataFrame:
    """Point-in-time join: for each (customer_id, event_timestamp) row returns the
    latest feature values at or before that time, within the view's TTL."""
    service = fs.get_feature_service(FEATURE_SERVICE)
    return fs.get_historical_features(entity_df=entity_df, features=service).to_df()


def materialize(fs, end: datetime | None = None, lookback_days: int = 3650):
    end = end or datetime.now(timezone.utc)
    fs.materialize(start_date=end - timedelta(days=lookback_days), end_date=end)


def online_features(fs, customer_ids: list[str]) -> pd.DataFrame:
    service = fs.get_feature_service(FEATURE_SERVICE)
    resp = fs.get_online_features(features=service, entity_rows=[{"customer_id": c} for c in customer_ids])
    return pd.DataFrame(resp.to_dict())
