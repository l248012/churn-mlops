"""Shared fixtures. The sample is the first 600 rows of the Apache-2.0 IBM Telco file,
so tests run in CI without DVC credentials."""
import copy
from pathlib import Path

import pytest

from churn.config import load_params
from churn.ingestion import load_raw, standardize

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_CSV = ROOT / "tests" / "fixtures" / "telco_sample.csv"
FULL_CSV = ROOT / "data" / "raw" / "telco_churn.csv"


@pytest.fixture(scope="session")
def params():
    p = copy.deepcopy(load_params())
    # Tiny search space keeps tests fast; production grid lives in configs/params.yaml.
    p["training"]["search_space"] = {"logistic_regression": {"C": [1.0]},
                                     "random_forest": {"n_estimators": [50], "max_depth": [6],
                                                       "min_samples_leaf": [5]}}
    p["data"]["expected_rows_min"] = 100
    return p


@pytest.fixture(scope="session")
def sample_df(params):
    return standardize(load_raw(SAMPLE_CSV), params["data"]["snapshot_timestamp"])


@pytest.fixture()
def record():
    """One valid /predict record."""
    return {"customer_id": "TEST-1", "tenure": 5, "phone_service": "Yes", "multiple_lines": "No",
            "internet_service": "Fiber optic", "online_security": "No", "online_backup": "No",
            "device_protection": "No", "tech_support": "No", "streaming_tv": "Yes",
            "streaming_movies": "No", "contract": "Month-to-month", "paperless_billing": "Yes",
            "payment_method": "Electronic check", "monthly_charges": 85.5, "total_charges": 420.0}


@pytest.fixture(scope="session")
def pipeline_run(tmp_path_factory, params):
    """Run the real pipeline steps (Feast + training + evaluation) once on the sample
    with a throwaway local MLflow store; shared by integration/model/API tests."""
    import os

    from churn import steps

    tmp = tmp_path_factory.mktemp("pipeline")
    old = os.environ.get("MLFLOW_TRACKING_URI")
    os.environ["MLFLOW_TRACKING_URI"] = f"sqlite:///{tmp}/mlflow.db"
    os.environ["MLFLOW_DISABLE_AGENT_HINT"] = "1"
    cwd = os.getcwd()
    os.chdir(tmp)  # MLflow writes ./mlruns artifacts relative to cwd
    try:
        report = steps.prepare(SAMPLE_CSV, tmp / "prep", feast_workdir=tmp / "feast", params=params)
        ctx = steps.provenance(SAMPLE_CSV)
        trained = steps.train(tmp / "prep/train.parquet", tmp / "prep/validation.parquet", tmp / "bundle",
                              ctx, params=params)
        decision = steps.evaluate(tmp / "bundle", tmp / "prep/test.parquet", trained["run_id"], tmp / "eval",
                                  params=params)
        version = steps.register(trained["run_id"], decision, params=params)
        yield {"dir": tmp, "report": report, "trained": trained, "decision": decision, "version": version}
    finally:
        os.chdir(cwd)
        if old is None:
            os.environ.pop("MLFLOW_TRACKING_URI", None)
        else:
            os.environ["MLFLOW_TRACKING_URI"] = old
