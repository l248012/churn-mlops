"""churn_monitoring: condition-triggered retraining.

Every 15 minutes, read drift and feedback metrics from Prometheus. If drift is
detected (enough samples, PSI above threshold) or labelled-feedback F1 falls
below the floor, trigger churn_training with the reason in its conf.
Loop protection: a cooldown since the last trigger (state file), and the training
DAG's max_active_runs=1 (a trigger during an active run just queues behind it).
Retraining does not change the drift signal by itself, so without the cooldown
the same drift would re-trigger every 15 minutes.
"""
from datetime import datetime, timedelta

from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sdk import dag, task

VENV = "/opt/churn-venv/bin/python"
STATE_FILE = "/opt/airflow/data/last_condition_trigger.json"


@dag(
    dag_id="churn_monitoring",
    schedule=timedelta(minutes=15),
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": "ml-engineering", "retries": 1, "retry_delay": timedelta(minutes=1)},
    params={"simulated_feedback_uri": ""},
    tags=["churn", "monitoring", "retraining"],
)
def churn_monitoring():

    @task.external_python(python=VENV, expect_airflow=False)
    def check_conditions(state_file: str) -> dict:
        import json
        import os
        import time

        from churn.config import load_params
        from churn.orchestration import decide_retrain, prometheus_value
        prom = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
        drift = prometheus_value(prom, "max(churn_drift_detected)")
        f1 = prometheus_value(prom, "min(churn_feedback_f1)")
        labels = prometheus_value(prom, "max(churn_feedback_labels)")
        last = None
        if os.path.exists(state_file):
            with open(state_file, encoding="utf-8") as fh:
                last = json.load(fh).get("ts")
        trigger, reason = decide_retrain(drift, f1, labels, last, time.time(), load_params()["monitoring"])
        print(f"drift={drift} feedback_f1={f1} labels={labels} -> trigger={trigger} ({reason})")
        if trigger:
            with open(state_file, "w", encoding="utf-8") as fh:
                json.dump({"ts": time.time(), "reason": reason}, fh)
        return {"trigger": trigger, "reason": reason}

    @task.short_circuit
    def should_trigger(decision: dict) -> bool:
        return decision["trigger"]

    decision = check_conditions(STATE_FILE)
    gate = should_trigger(decision)
    trigger = TriggerDagRunOperator(
        task_id="trigger_churn_training",
        trigger_dag_id="churn_training",
        # Labelled (simulated) feedback batch to include, from the DAG param or an Airflow Variable.
        conf={"reason": "condition",
              "extra_data_uri": "{{ params.simulated_feedback_uri or var.value.get('simulated_feedback_uri', '') }}",
              "request_build": True},
        wait_for_completion=False,
    )
    gate >> trigger


churn_monitoring()
