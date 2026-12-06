"""MLflow tracking + Model Registry helpers.

Lifecycle (model-version tag `status`):
  candidate -> registered automatically by the pipeline after passing gates
  approved  -> set by a human through the promotion workflow
  rejected  -> failed comparison/review (pipeline or human)
  deployed  -> currently serving; also carries the alias `champion`
The alias `previous_champion` keeps the last deployed version for rollback.
Connection comes from the standard MLFLOW_TRACKING_URI / MLFLOW_TRACKING_USERNAME /
MLFLOW_TRACKING_PASSWORD environment variables (never hard-coded).
"""
import os
import tempfile
from pathlib import Path

import mlflow
from mlflow.exceptions import MlflowException
from mlflow.tracking import MlflowClient

from churn.predict import ModelBundle

STATUSES = {"candidate", "approved", "rejected", "deployed"}
BUNDLE_DIR = "bundle"
SKOPS_TRUSTED_TYPES = ["sklearn.tree._tree.Tree"]
MODEL_URI_TAG = "logged_model_uri"


def client() -> MlflowClient:
    return MlflowClient()


def log_bundle(bundle: ModelBundle, input_example=None) -> None:
    """Log the bundle (joblib + metadata) and an MLflow sklearn model to the active run."""
    with tempfile.TemporaryDirectory() as tmp:
        bundle.save(tmp)
        mlflow.log_artifacts(tmp, artifact_path=BUNDLE_DIR)
    # MLflow 3 serializes with skops (safer than pickle) and refuses non-allowlisted
    # types; the RandomForest's internal Tree type is the only one our models need.
    info = mlflow.sklearn.log_model(bundle.model, name="model", input_example=input_example,
                                    serialization_format="skops", skops_trusted_types=SKOPS_TRUSTED_TYPES)
    # Remember the MLflow 3 logged-model URI (models:/m-...) on the run so a later, separate
    # registration step can find it (see register()).
    mlflow.set_tag(MODEL_URI_TAG, info.model_uri)


def register(run_id: str, model_name: str, tags: dict) -> str:
    """Register the run's MLflow model; returns the new version number as a string.

    Registers by the logged-model URI rather than `runs:/<id>/model`: DagsHub's MLflow server
    cannot resolve a logged model from a run path ("Unable to find a logged_model with
    artifact_path model"), but accepts the models:/m-... URI (verified 2026-12-06).
    """
    uri = client().get_run(run_id).data.tags.get(MODEL_URI_TAG)
    if not uri:
        raise ValueError(f"run {run_id} has no {MODEL_URI_TAG} tag; was the model logged?")
    mv = mlflow.register_model(uri, model_name, tags={**tags, "run_id": run_id})
    return str(mv.version)


def set_status(model_name: str, version: str, status: str, reason: str = "") -> None:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {sorted(STATUSES)}")
    c = client()
    c.set_model_version_tag(model_name, version, "status", status)
    if reason:
        c.set_model_version_tag(model_name, version, f"{status}_reason", reason[:500])


def get_alias_version(model_name: str, alias: str):
    try:
        return client().get_model_version_by_alias(model_name, alias)
    except MlflowException:
        return None


def download_bundle(model_name: str, version: str, dest: str | Path) -> Path:
    """Fetch the exact bundle of a registered version (used by image builds)."""
    mv = client().get_model_version(model_name, version)
    run_id = mv.run_id or mv.tags.get("run_id")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    mlflow.artifacts.download_artifacts(run_id=run_id, artifact_path=BUNDLE_DIR, dst_path=str(dest))
    return dest / BUNDLE_DIR


def tracking_configured() -> bool:
    return bool(os.environ.get("MLFLOW_TRACKING_URI"))
