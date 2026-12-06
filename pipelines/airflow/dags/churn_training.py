"""churn_training: the single entry point for (re)training.

ingest -> validate -> submit_kfp -> wait_for_kfp -> record_outcome
Airflow owns scheduling, data acquisition and validation; Kubeflow Pipelines
owns the ML graph (features, training, evaluation, registration, image build).
Runs weekly (scheduled retraining) and when churn_monitoring triggers it.
Task code runs in /opt/churn-venv (see docker/Dockerfile.airflow) because the KFP
SDK cannot share Airflow's dependency constraints.
"""
from datetime import datetime, timedelta

from airflow.sdk import dag, get_current_context, task

VENV = "/opt/churn-venv/bin/python"


@dag(
    dag_id="churn_training",
    schedule="@weekly",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,  # never two trainings at once (part of loop protection)
    default_args={"owner": "ml-engineering", "retries": 2, "retry_delay": timedelta(minutes=1)},
    params={"reason": "scheduled", "extra_data_uri": "", "request_build": True},
    tags=["churn", "training", "kfp"],
)
def churn_training():

    @task.external_python(python=VENV, expect_airflow=False)
    def ingest(dag_run_id: str) -> dict:
        """Fetch the pinned raw snapshot and verify its checksum."""
        import re

        from churn.config import load_params
        from churn.ingestion import download, sha256_of
        p = load_params()
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", dag_run_id)
        path = download(p["data"]["source_url"], f"/opt/airflow/data/runs/{safe}/raw.csv", p["data"]["sha256"])
        return {"path": str(path), "sha256": sha256_of(path), "source": p["data"]["source_url"]}

    @task.external_python(python=VENV, expect_airflow=False)
    def validate(ingested: dict, extra_data_uri: str) -> dict:
        """Schema + data-quality checks on exactly the bytes KFP will train on."""
        import os

        import pandas as pd

        from churn.config import load_params
        from churn.ingestion import fetch, load_dataset, md5_of, upload
        from churn.validation import validate_batch
        p = load_params()
        if extra_data_uri:
            extra = fetch(extra_data_uri, os.path.dirname(ingested["path"]) + "/extra.csv")
            os.environ["CHURN_EXTRA_DATA"] = str(extra)
        df = load_dataset(ingested["path"], p)
        report = validate_batch(df, p["data"]["expected_rows_min"])
        if extra_data_uri:
            report["simulated_rows"] = int(len(pd.read_csv(os.environ["CHURN_EXTRA_DATA"])))
        md5 = md5_of(ingested["path"])
        data_uri = ingested["source"]
        staging = os.environ.get("STAGING_S3_PREFIX")  # e.g. s3://<bucket>/churn/validated
        if staging:  # hand KFP the validated snapshot through object storage
            data_uri = upload(ingested["path"], f"{staging.rstrip('/')}/{md5}.csv")
        print(f"validation passed: {report}")
        return {"data_uri": data_uri, "data_md5": md5, "extra_data_uri": extra_data_uri, **report}

    @task.external_python(python=VENV, expect_airflow=False, retries=3)
    def submit_kfp(validated: dict, reason: str, request_build: bool, dag_run_id: str) -> str:
        from churn.orchestration import submit_run
        run_id = submit_run("/opt/airflow/pipelines/churn_pipeline.yaml",
                            {"data_uri": validated["data_uri"], "data_md5": validated["data_md5"],
                             "extra_data_uri": validated["extra_data_uri"], "request_build": request_build},
                            run_name=f"airflow-{reason}-{dag_run_id}"[:100])
        print(f"submitted KFP run {run_id}")
        return run_id

    # retries=0: a FAILED pipeline must fail the DAG run, not be re-polled; transient
    # API errors are retried inside wait_run.
    @task.external_python(python=VENV, expect_airflow=False, retries=0, execution_timeout=timedelta(minutes=75))
    def wait_for_kfp(kfp_run_id: str) -> str:  # "run_id" is reserved by Airflow's context
        from churn.orchestration import wait_run
        return wait_run(kfp_run_id)

    @task.external_python(python=VENV, expect_airflow=False)
    def record_outcome(kfp_run_id: str, state: str) -> dict:
        from churn.config import load_params
        from churn.orchestration import mlflow_outcome
        outcome = mlflow_outcome(kfp_run_id, load_params()["registry"]["model_name"])
        print(f"pipeline outcome: {outcome}")
        return outcome

    @task
    def run_context() -> dict:
        ctx = get_current_context()
        return {"dag_run_id": ctx["run_id"], "reason": ctx["params"]["reason"],
                "extra_data_uri": ctx["params"]["extra_data_uri"],
                "request_build": bool(ctx["params"]["request_build"])}

    c = run_context()
    ing = ingest(c["dag_run_id"])
    val = validate(ing, c["extra_data_uri"])
    kfp_run_id = submit_kfp(val, c["reason"], c["request_build"], c["dag_run_id"])
    state = wait_for_kfp(kfp_run_id)
    record_outcome(kfp_run_id, state)


churn_training()
