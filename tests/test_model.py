"""Model tests: output shape/validity, gates, champion comparison, regression and
an end-to-end integration run of the real pipeline steps."""
import json
from pathlib import Path

import numpy as np
import pytest

from churn import registry
from churn.evaluate import check_gates, compare_to_champion
from churn.monitoring import build_baseline, drift_report
from churn.predict import InvalidRequest, ModelBundle
from churn.train import grid

REFERENCE = json.loads((Path(__file__).parent / "reference_metrics.json").read_text())


def test_grid_expands_search_space(params):
    kinds = [k for k, _ in grid(params["training"]["search_space"])]
    assert kinds == ["logistic_regression", "random_forest"]


def test_gates():
    gates = {"roc_auc_min": 0.75, "f1_min": 0.5}
    assert check_gates({"roc_auc": 0.8, "f1": 0.6}, gates) == (True, [])
    ok, reasons = check_gates({"roc_auc": 0.7, "f1": 0.4}, gates)
    assert not ok and len(reasons) == 2


def test_compare_to_champion():
    rule = {"roc_auc_max_drop": 0.01, "f1_max_drop": 0.02}
    champ = {"roc_auc": 0.85, "f1": 0.62}
    assert compare_to_champion({"roc_auc": 0.845, "f1": 0.61}, champ, rule)[0]
    assert not compare_to_champion({"roc_auc": 0.80, "f1": 0.61}, champ, rule)[0]
    assert compare_to_champion({"roc_auc": 0.5, "f1": 0.1}, None, rule)[0]  # first model: gates decide


@pytest.mark.integration
def test_pipeline_end_to_end(pipeline_run):
    rep, dec = pipeline_run["report"], pipeline_run["decision"]
    assert rep["feast"]["mismatches"] == 0
    assert set(rep["splits"]) == {"train", "validation", "test"}
    assert dec["test_rows"] == rep["splits"]["test"]["rows"]
    assert pipeline_run["trained"]["run_id"]
    assert (pipeline_run["dir"] / "eval" / "roc_curve.png").exists()


@pytest.mark.integration
def test_model_outputs_valid_probabilities(pipeline_run, record):
    bundle = ModelBundle.load(pipeline_run["dir"] / "bundle")
    out = bundle.predict([record, dict(record, contract="Two year", tenure=60, total_charges=5000.0)])
    assert len(out) == 2
    assert all(0.0 <= o["churn_probability"] <= 1.0 and isinstance(o["churn"], bool) for o in out)
    # sanity: a long two-year-contract customer is less likely to churn
    assert out[1]["churn_probability"] < out[0]["churn_probability"]
    with pytest.raises(InvalidRequest):
        bundle.predict([dict(record, contract="Weekly")])


@pytest.mark.integration
def test_regression_against_reference_metrics(pipeline_run):
    """Fails if the same code + sample data produces a clearly worse model than recorded."""
    m = pipeline_run["decision"]["test_metrics"]
    tol = REFERENCE["tolerance"]
    assert m["roc_auc"] >= REFERENCE["sample_test_metrics"]["roc_auc"] - tol
    assert m["f1"] >= REFERENCE["sample_test_metrics"]["f1"] - tol


@pytest.mark.integration
def test_registry_roundtrip(pipeline_run, params, tmp_path):
    version = pipeline_run["version"]
    if not pipeline_run["decision"]["passed"]:
        assert version == ""
        pytest.skip("sample model did not pass gates; registration correctly skipped")
    name = params["registry"]["model_name"]
    mv = registry.client().get_model_version(name, version)
    assert mv.tags["status"] == "candidate"
    bundle = ModelBundle.load(registry.download_bundle(name, version, tmp_path))
    assert bundle.metadata["git_sha"] and bundle.metadata["data_md5"]
    assert bundle.metadata["run_id"] == mv.run_id
    with pytest.raises(ValueError):
        registry.set_status(name, version, "promoted-without-review")


def test_drift_detection(sample_df, params):
    from churn.features import engineer
    f = params["features"]
    df = engineer(sample_df)
    base = build_baseline(df, f["numeric"], f["categorical"])
    same = drift_report(base, df, 0.2, 200)
    assert not same["drift_detected"] and same["max_psi"] < 0.05
    shifted = df.assign(monthly_charges=df["monthly_charges"] * 1.6, contract="Month-to-month")
    rep = drift_report(base, shifted, 0.2, 200)
    assert rep["drift_detected"] and {"monthly_charges", "contract"} <= set(rep["drifted_features"])
    few = drift_report(base, shifted.head(50), 0.2, 200)
    assert not few["drift_detected"] and not few["sufficient_samples"]
    assert np.isfinite(list(rep["psi"].values())).all()
