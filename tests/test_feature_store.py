"""Feast tests: definitions, entity keys, timestamps, TTL/staleness, nulls and
offline/online consistency (training-serving skew)."""
from datetime import timedelta

import pandas as pd
import pytest

from churn import feature_store as fstore
from churn.features import engineer

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def fs_and_features(tmp_path_factory, params):
    from churn.ingestion import load_raw, standardize
    from conftest import SAMPLE_CSV
    df = standardize(load_raw(SAMPLE_CSV), params["data"]["snapshot_timestamp"])
    feats = engineer(df)
    repo = fstore.prepare_repo(tmp_path_factory.mktemp("feast"))
    fstore.write_offline_source(feats, repo)
    fs = fstore.apply(repo)
    ts = pd.to_datetime(feats["event_timestamp"], utc=True).max()
    fstore.materialize(fs, end=ts.to_pydatetime() + timedelta(seconds=1))
    return fs, feats, ts


def test_definitions_registered(fs_and_features):
    fs, _, _ = fs_and_features
    fv = fs.get_feature_view("customer_features")
    assert fv.entities == ["customer"]
    assert fv.ttl == timedelta(days=90)
    names = {f.name for f in fv.features}  # schema also lists the join key
    assert {"tenure", "avg_monthly_spend", "contract"} <= names
    assert not names & {"churn", "customer_id", "gender", "senior_citizen"}


def test_offline_source_schema_keys_and_timestamps(fs_and_features, params):
    fs, _, _ = fs_and_features
    from pathlib import Path
    src = pd.read_parquet(Path(fs.repo_path) / "data" / "customer_features.parquet")
    assert src["customer_id"].is_unique and src["customer_id"].notna().all()
    assert str(src["event_timestamp"].dtype).startswith("datetime64") and src["event_timestamp"].notna().all()
    assert not {"churn", *params["features"]["sensitive"]} & set(src.columns)
    assert src[params["features"]["numeric"] + params["features"]["categorical"]].notna().all().all()
    assert (src["tenure"] >= 0).all() and (src["monthly_charges"] > 0).all()


def test_point_in_time_retrieval_and_staleness(fs_and_features):
    fs, feats, ts = fs_and_features
    ids = feats["customer_id"].head(3).tolist()
    entity = pd.DataFrame({"customer_id": ids * 3,
                           "event_timestamp": [ts + timedelta(days=1)] * 3      # fresh
                           + [ts - timedelta(days=1)] * 3                     # before features existed
                           + [ts + timedelta(days=120)] * 3})                 # beyond 90-day TTL
    out = fstore.historical_features(fs, entity)
    fresh = out[out["event_timestamp"] == ts + timedelta(days=1)]
    assert fresh["tenure"].notna().all()
    assert out[out["event_timestamp"] == ts - timedelta(days=1)]["tenure"].isna().all()
    assert out[out["event_timestamp"] == ts + timedelta(days=120)]["tenure"].isna().all()


def test_online_matches_offline_and_is_fresh(fs_and_features, params):
    fs, feats, ts = fs_and_features
    ids = feats["customer_id"].head(10).tolist()
    online = fstore.online_features(fs, ids).set_index("customer_id")
    cols = params["features"]["numeric"] + params["features"]["categorical"]
    offline = feats.set_index("customer_id").loc[ids, cols]
    pd.testing.assert_frame_equal(online[cols].astype(str), offline.astype(str), check_dtype=False)
    resp = fs.get_online_features(features=fs.get_feature_service(fstore.FEATURE_SERVICE),
                                  entity_rows=[{"customer_id": ids[0]}]).to_dict(include_event_timestamps=True)
    raw_ts = resp["tenure__ts"][0]
    # Feast returns epoch seconds (int) for event timestamps
    event_ts = pd.to_datetime(raw_ts, unit="s", utc=True) if isinstance(raw_ts, (int, float)) else \
        pd.to_datetime(raw_ts, utc=True)
    assert event_ts == ts
    assert ts - event_ts <= timedelta(days=90)


def test_unknown_entity_returns_nulls(fs_and_features):
    fs, _, _ = fs_and_features
    out = fstore.online_features(fs, ["NO-SUCH-CUSTOMER"])
    assert out["tenure"].isna().all()
