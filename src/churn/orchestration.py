"""Functions used by the Airflow DAGs (run inside the isolated task venv).

KFP access: the KFP API is reached through the Kubernetes API server's service
proxy with a ServiceAccount token whose RBAC only allows get/create on the
ml-pipeline service proxy (k8s/kfp-client-rbac.yaml). Nothing about KFP is
published on a host port.
"""
import json
import os
import time
import urllib.parse
import urllib.request

TERMINAL = {"SUCCEEDED", "FAILED", "SKIPPED", "CANCELED", "CANCELLED"}


def kfp_client():
    import kfp
    server = os.environ["KFP_K8S_API"]  # e.g. https://<minikube-node-ip>:8443
    host = f"{server}/api/v1/namespaces/kubeflow/services/ml-pipeline:http/proxy"
    with open(os.environ["KFP_TOKEN_FILE"], encoding="utf-8") as fh:
        token = fh.read().strip()
    return kfp.Client(host=host, existing_token=token, ssl_ca_cert=os.environ["KFP_CA_FILE"])


def submit_run(package: str, arguments: dict, run_name: str, experiment: str = "churn-airflow") -> str:
    client = kfp_client()
    run = client.create_run_from_pipeline_package(package, arguments=arguments, run_name=run_name,
                                                  experiment_name=experiment)
    return run.run_id


def wait_run(run_id: str, timeout_s: int = 3600, poll_s: int = 20, max_api_errors: int = 5) -> str:
    """Poll until the run reaches a terminal state. Transient API errors are retried
    here (bounded); a non-SUCCEEDED terminal state raises so the Airflow task fails."""
    deadline, errors, state = time.time() + timeout_s, 0, "UNKNOWN"
    while time.time() < deadline:
        try:
            state = str(kfp_client().get_run(run_id).state).upper()
            errors = 0
        except Exception as exc:  # noqa: BLE001 - network hiccup: retry a few times
            errors += 1
            print(f"KFP status check failed ({errors}/{max_api_errors}): {type(exc).__name__}")
            if errors >= max_api_errors:
                raise
        print(f"KFP run {run_id}: {state}")
        if state in TERMINAL:
            if state != "SUCCEEDED":
                raise RuntimeError(f"KFP run {run_id} finished with state {state}")
            return state
        time.sleep(poll_s)
    raise TimeoutError(f"KFP run {run_id} still {state} after {timeout_s}s")


def mlflow_outcome(kfp_run_id: str, model_name: str) -> dict:
    """Find the MLflow parent run created by this KFP run and its registry outcome."""
    from mlflow.tracking import MlflowClient
    c = MlflowClient()
    exp = c.get_experiment_by_name(os.environ.get("MLFLOW_EXPERIMENT_NAME", "churn-training"))
    runs = c.search_runs([exp.experiment_id], f"tags.kfp_run_id = '{kfp_run_id}' and tags.stage = 'training-pipeline'")
    if not runs:
        return {"kfp_run_id": kfp_run_id, "status": "no-mlflow-run"}
    run = runs[0]
    versions = c.search_model_versions(f"name = '{model_name}' and run_id = '{run.info.run_id}'")
    return {"kfp_run_id": kfp_run_id, "mlflow_run_id": run.info.run_id,
            "status": run.data.tags.get("status"), "rejection_reason": run.data.tags.get("rejection_reason", ""),
            "test_roc_auc": run.data.metrics.get("test_roc_auc"), "test_f1": run.data.metrics.get("test_f1"),
            "registered_version": versions[0].version if versions else None}


def prometheus_value(base_url: str, query: str):
    url = f"{base_url}/api/v1/query?{urllib.parse.urlencode({'query': query})}"
    if not url.startswith(("http://", "https://")):
        raise ValueError("prometheus url must be http(s)")
    # scheme checked
    with urllib.request.urlopen(url, timeout=10) as resp:  # nosec B310
        result = json.load(resp)["data"]["result"]
    return float(result[0]["value"][1]) if result else None


def decide_retrain(drift: float | None, feedback_f1: float | None, feedback_labels: float | None,
                   last_trigger_ts: float | None, now: float, mon: dict) -> tuple[bool, str]:
    """Condition trigger with loop protection (cooldown since the last trigger)."""
    if last_trigger_ts and now - last_trigger_ts < mon["retrain_cooldown_hours"] * 3600:
        return False, "cooldown active"
    if drift is not None and drift >= 1:
        return True, "data drift detected (PSI above threshold with enough samples)"
    if (feedback_f1 is not None and feedback_labels is not None
            and feedback_labels >= mon["feedback_min_labels"] and feedback_f1 < mon["feedback_f1_min"]):
        return True, f"feedback F1 {feedback_f1:.3f} below {mon['feedback_f1_min']}"
    return False, "no trigger condition met"
