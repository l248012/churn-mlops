"""Unit tests for feature engineering, preprocessing and the deterministic split."""
import pandas as pd

from churn.config import feature_columns
from churn.features import assign_split, build_preprocessor, engineer


def test_engineered_values(record):
    out = engineer(pd.DataFrame([record])).iloc[0]
    assert out["avg_monthly_spend"] == round(420.0 / 5, 4)
    # phone + streaming_tv + internet = 3 services
    assert out["num_services"] == 3


def test_zero_tenure_does_not_divide_by_zero(record):
    out = engineer(pd.DataFrame([dict(record, tenure=0, total_charges=0.0)])).iloc[0]
    assert out["avg_monthly_spend"] == 0.0


def test_model_features_exclude_id_label_and_sensitive(params):
    cols = feature_columns(params)
    for forbidden in ["customer_id", "churn", *params["features"]["sensitive"]]:
        assert forbidden not in cols


def test_preprocessor_ignores_unknown_categories(sample_df, params):
    f = params["features"]
    df = engineer(sample_df)
    pre = build_preprocessor(f["numeric"], f["categorical"]).fit(df)
    unseen = df.head(1).assign(contract="Lifetime")
    assert pre.transform(unseen).shape[0] == 1


def test_split_is_deterministic_and_stable_when_rows_are_added():
    ids = pd.Series([f"C{i}" for i in range(2000)])
    a = assign_split(ids, 42, 0.7, 0.15)
    more = pd.concat([ids, pd.Series([f"NEW{i}" for i in range(500)])], ignore_index=True)
    b = assign_split(more, 42, 0.7, 0.15)
    assert (a == b.iloc[:2000]).all()  # existing customers never move between splits
    shares = a.value_counts(normalize=True)
    assert abs(shares["train"] - 0.7) < 0.03 and abs(shares["test"] - 0.15) < 0.03


def test_split_is_approximately_stratified(sample_df, params):
    s = params["split"]
    split = assign_split(sample_df["customer_id"], s["seed"], s["train"], s["validation"])
    rates = sample_df.groupby(split)["churn"].mean()
    assert (rates - sample_df["churn"].mean()).abs().max() < 0.08  # small sample tolerance


def test_simulated_copy_lands_in_source_customers_split():
    """Leakage guard: a simulated row derived from customer X must never be in a different split than X."""
    from churn.features import SIMULATED_PREFIX, assign_split
    ids = pd.Series([f"{i:04d}-ABCDE" for i in range(500)])
    real = assign_split(ids, 42, 0.7, 0.15)
    sim = assign_split(SIMULATED_PREFIX + ids, 42, 0.7, 0.15)
    assert (real.values == sim.values).all()
