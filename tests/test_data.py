"""Data tests: ingestion, schema, missing values, types and invalid records."""
import pandas as pd
import pytest

from churn.ingestion import download, sha256_of, standardize
from churn.validation import DataValidationError, validate_batch, validate_record
from conftest import FULL_CSV


def test_standardize_schema_and_types(sample_df):
    assert sample_df["churn"].isin([0, 1]).all()
    assert sample_df["total_charges"].dtype == float
    assert set(sample_df["senior_citizen"]) <= {"No", "Yes"}
    assert "event_timestamp" in sample_df


def test_blank_total_charges_become_zero_only_for_new_customers():
    raw = pd.DataFrame({"customerID": ["a", "b"], "SeniorCitizen": [0, 1], "TotalCharges": [" ", "10.5"],
                        "Churn": ["No", "Yes"]})
    df = standardize(raw, "2026-12-01T00:00:00Z")
    assert df["total_charges"].tolist() == [0.0, 10.5]


def test_valid_batch_passes(sample_df):
    report = validate_batch(sample_df, min_rows=100)
    assert report["rows"] == len(sample_df)


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.drop(columns=["contract"]), "missing columns"),
    (lambda d: d.assign(contract="Weekly"), "contract"),
    (lambda d: d.assign(tenure=-1), "tenure"),
    (lambda d: d.assign(monthly_charges="abc"), "monthly_charges"),
    (lambda d: pd.concat([d, d.head(1)]), "unique"),
    (lambda d: d.assign(payment_method=None), "nulls"),
    (lambda d: d.assign(churn=2), "churn"),
])
def test_invalid_batches_are_rejected(sample_df, mutate, message):
    with pytest.raises(DataValidationError) as exc:
        validate_batch(mutate(sample_df.copy()), min_rows=1)
    assert message in str(exc.value)


def test_min_rows(sample_df):
    with pytest.raises(DataValidationError):
        validate_batch(sample_df.head(5), min_rows=100)


def test_validate_record(record):
    assert validate_record(record) == []
    bad = dict(record, tenure="5", contract="Weekly", extra=1)
    del bad["monthly_charges"]
    errors = validate_record(bad)
    assert any("monthly_charges" in e for e in errors)
    assert any("tenure" in e for e in errors)
    assert any("contract" in e for e in errors)
    assert any("unknown fields" in e for e in errors)
    assert validate_record(dict(record, tenure=True))  # booleans are not numbers
    assert validate_record("not a dict")


def test_download_rejects_checksum_mismatch(tmp_path, monkeypatch):
    def fake_retrieve(url, dest):
        open(dest, "w").write("tampered")
    monkeypatch.setattr("urllib.request.urlretrieve", fake_retrieve)
    with pytest.raises(ValueError, match="checksum"):
        download("https://example.invalid/x.csv", tmp_path / "x.csv", expected_sha256="0" * 64)
    assert not (tmp_path / "x.csv").exists()
    with pytest.raises(ValueError, match="https"):
        download("http://example.invalid/x.csv", tmp_path / "x.csv")


@pytest.mark.skipif(not FULL_CSV.exists(), reason="full dataset not pulled (dvc pull)")
def test_full_dataset_matches_pinned_checksum(params):
    assert sha256_of(FULL_CSV) == params["data"]["sha256"]
