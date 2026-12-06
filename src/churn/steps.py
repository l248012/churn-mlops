"""Pipeline steps. Each KFP component is a thin wrapper around one of these
functions, so the ML logic exists once and is unit/integration tested here.

prepare  -> Step A: validation, feature engineering, Feast retrieval, split
train    -> Step B: grid search on train/validation, MLflow trial runs
evaluate -> Step C: held-out test metrics, gates, champion comparison, MLflow logging
register -> Step D: conditional registration as `candidate`
"""
import hashlib
import json
import os
import subprocess  # nosec B404 - only used for a fixed `git rev-parse` call
import tempfile
from pathlib import Path

import mlflow
import pandas as pd

from churn import feature_store as fstore
from churn import registry
from churn.config import REPO_ROOT, load_params
from churn.evaluate import check_gates, compare_to_champion, compute_metrics, save_plots, subgroup_metrics
from churn.features import assign_split, engineer
from churn.ingestion import load_raw, standardize
from churn.monitoring import build_baseline
from churn.predict import ModelBundle
from churn.train import tune
from churn.validation import validate_batch

LABEL_DELAY = pd.Timedelta(days=1)  # constructed: label observed one day after the feature snapshot


def md5_of(path) -> str:
    """Same hash DVC records in .dvc files, linking a run to a DVC data version."""
    h = hashlib.md5()  # nosec B324 - content fingerprint, not security
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def provenance(raw_csv=None) -> dict:
    """Code, data and feature-definition versions recorded with every run."""
    sha = os.environ.get("GIT_SHA")
    if not sha:
        try:
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True,  # nosec
                                 text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            sha = "unknown"
    out = {"git_sha": sha,
           "feature_definitions_sha256": hashlib.sha256(
               (fstore.DEFINITIONS / "features.py").read_bytes()).hexdigest()[:16],
           "feature_service": fstore.FEATURE_SERVICE}
    if raw_csv:
        out["data_md5"] = md5_of(raw_csv)
    return out


def load_dataset(raw_csv, params: dict) -> pd.DataFrame:
    """Raw vendor CSV -> project schema. Extra (simulated) batches already in project
    schema can be appended via a sibling file listed in the env var CHURN_EXTRA_DATA."""
    df = standardize(load_raw(raw_csv), params["data"]["snapshot_timestamp"])
    extra = os.environ.get("CHURN_EXTRA_DATA")
    if extra and Path(extra).exists():
        add = pd.read_csv(extra, dtype={"customer_id": str})
        add["event_timestamp"] = pd.to_datetime(add["event_timestamp"], utc=True)
        df["event_timestamp"] = pd.to_datetime(df["event_timestamp"], utc=True)
        df = pd.concat([df, add[df.columns]], ignore_index=True)
    return df


def prepare(raw_csv, out_dir, feast_workdir=None, params=None) -> dict:
    params = params or load_params()
    f = params["features"]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df = load_dataset(raw_csv, params)
    report = {"validation": validate_batch(df, params["data"]["expected_rows_min"])}
    feats = engineer(df)

    # Feast: write offline source, register definitions, point-in-time training retrieval.
    repo = fstore.prepare_repo(feast_workdir)
    fstore.write_offline_source(feats, repo)
    fs = fstore.apply(repo)
    entity_df = df[["customer_id", f["target"], *f["sensitive"]]].copy()
    entity_df["event_timestamp"] = pd.to_datetime(feats["event_timestamp"], utc=True) + LABEL_DELAY
    training = fstore.historical_features(fs, entity_df)
    model_cols = f["numeric"] + f["categorical"]
    missing = int(training[model_cols].isna().any(axis=1).sum())
    if missing:  # stale (outside TTL) or absent features -> refuse to train on them
        raise ValueError(f"{missing} rows have missing/stale features after point-in-time join")

    # Materialize and check offline/online consistency for a sample of customers.
    fstore.materialize(fs, end=training["event_timestamp"].max().to_pydatetime())
    sample = training.sort_values("customer_id").head(25)
    online = fstore.online_features(fs, sample["customer_id"].tolist()).set_index("customer_id")
    offline = sample.set_index("customer_id")[model_cols]
    mismatches = int((online[model_cols].astype(str) != offline.astype(str)).to_numpy().sum())
    if mismatches:
        raise ValueError(f"offline/online feature mismatch in {mismatches} values")
    report["feast"] = {"rows": int(len(training)), "online_sample": len(sample), "mismatches": 0}

    training["split"] = assign_split(training["customer_id"], params["split"]["seed"],
                                     params["split"]["train"], params["split"]["validation"])
    report["splits"] = {}
    for name, part in training.groupby("split"):
        part.drop(columns="split").to_parquet(out_dir / f"{name}.parquet", index=False)
        report["splits"][name] = {"rows": int(len(part)), "churn_rate": round(float(part[f["target"]].mean()), 4)}
    report["provenance"] = provenance(raw_csv)
    (out_dir / "prepare_report.json").write_text(json.dumps(report, indent=2))
    return report


def train(train_pq, val_pq, bundle_dir, context: dict, params=None) -> dict:
    """Tune on train/validation; log one nested MLflow run per trial. Returns run id + best trial."""
    params = params or load_params()
    f = params["features"]
    tr, va = pd.read_parquet(train_pq), pd.read_parquet(val_pq)
    tracking = registry.tracking_configured()
    if tracking:
        mlflow.set_experiment(os.environ.get("MLFLOW_EXPERIMENT_NAME", "churn-training"))
        mlflow.start_run(run_name=context.get("run_name"))
        mlflow.set_tags({**context, "stage": "training-pipeline", "status": "evaluating"})
        mlflow.log_params({"train_rows": len(tr), "validation_rows": len(va),
                           "selection_metric": "validation_roc_auc"})

    def on_trial(t):
        if not tracking:
            return
        with mlflow.start_run(run_name=f"{t['kind']}", nested=True):
            mlflow.set_tags({"model_type": t["kind"], **context})
            mlflow.log_params(t["hyperparams"])
            mlflow.log_metrics({f"val_{k}": v for k, v in t["val_metrics"].items()})
            mlflow.log_metric("train_seconds", t["train_seconds"])

    try:
        best = tune(tr, va, params, on_trial)
        metadata = {"model_type": best["kind"], "hyperparams": best["hyperparams"],
                    "validation_metrics": best["val_metrics"], "train_seconds": best["train_seconds"],
                    "numeric": f["numeric"], "categorical": f["categorical"],
                    "threshold": params["evaluation"]["threshold"],
                    "drift_baseline": build_baseline(tr, f["numeric"], f["categorical"]), **context}
        ModelBundle(best["model"], metadata).save(bundle_dir)
        run_id = None
        if tracking:
            mlflow.set_tags({"model_type": best["kind"]})
            mlflow.log_params({f"best_{k}": v for k, v in best["hyperparams"].items()})
            mlflow.log_metrics({f"val_{k}": v for k, v in best["val_metrics"].items()})
            mlflow.log_metric("train_seconds", best["train_seconds"])
            run_id = mlflow.active_run().info.run_id
    finally:
        if tracking:
            mlflow.end_run()
    return {"run_id": run_id or "", "model_type": best["kind"], "val_metrics": best["val_metrics"]}


def _champion_metrics(test: pd.DataFrame, params: dict, target: str):
    """Score the deployed (champion) model on the SAME test data as the candidate."""
    if not registry.tracking_configured():
        return None, None
    mv = registry.get_alias_version(params["registry"]["model_name"], params["registry"]["champion_alias"])
    if mv is None:
        return None, None
    with tempfile.TemporaryDirectory() as tmp:
        champ = ModelBundle.load(registry.download_bundle(mv.name, mv.version, tmp))
    cols = champ.metadata["numeric"] + champ.metadata["categorical"]
    proba = champ.model.predict_proba(test[cols])[:, 1]
    return str(mv.version), compute_metrics(test[target], proba, params["evaluation"]["threshold"])


def evaluate(bundle_dir, test_pq, run_id: str, out_dir, params=None) -> dict:
    params = params or load_params()
    f, ev = params["features"], params["evaluation"]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle = ModelBundle.load(bundle_dir)
    test = pd.read_parquet(test_pq)
    cols = bundle.metadata["numeric"] + bundle.metadata["categorical"]
    proba = bundle.model.predict_proba(test[cols])[:, 1]
    metrics = compute_metrics(test[f["target"]], proba, ev["threshold"])
    gates_ok, gate_reasons = check_gates(metrics, ev["gates"])
    champ_version, champ_metrics = _champion_metrics(test, params, f["target"])
    cmp_ok, cmp_reasons = compare_to_champion(metrics, champ_metrics, ev["non_regression"])
    fairness = subgroup_metrics(test, proba, f["target"], f["sensitive"], ev["threshold"])
    decision = {"passed": bool(gates_ok and cmp_ok), "test_metrics": metrics,
                "gates_passed": gates_ok, "gate_reasons": gate_reasons,
                "champion_version": champ_version, "champion_test_metrics": champ_metrics,
                "comparison_passed": cmp_ok, "comparison_reasons": cmp_reasons,
                "test_rows": int(len(test)), "fairness": fairness}
    bundle.metadata["test_metrics"] = metrics
    bundle.save(bundle_dir)
    plots = save_plots(test[f["target"]], proba, ev["threshold"], out_dir)
    (out_dir / "decision.json").write_text(json.dumps(decision, indent=2))
    if registry.tracking_configured() and run_id:
        with mlflow.start_run(run_id=run_id):
            mlflow.log_metrics({f"test_{k}": v for k, v in metrics.items()})
            if champ_metrics:
                mlflow.log_metrics({f"champion_test_{k}": v for k, v in champ_metrics.items()})
            for p in plots:
                mlflow.log_artifact(str(p), artifact_path="plots")
            mlflow.log_dict(decision, "evaluation/decision.json")
            mlflow.set_tags({"gates_passed": str(gates_ok), "comparison_passed": str(cmp_ok),
                             "status": "candidate" if decision["passed"] else "rejected",
                             "rejection_reason": "; ".join(gate_reasons + (cmp_reasons if not cmp_ok else []))[:500]})
            registry.log_bundle(bundle, input_example=test[cols].head(2))
    return decision


def register(run_id: str, decision: dict, params=None) -> str:
    """Register only models that passed gates + comparison. Returns version or ''."""
    params = params or load_params()
    if not decision.get("passed") or not run_id:
        return ""
    name = params["registry"]["model_name"]
    version = registry.register(run_id, name, {"status": "candidate"})
    registry.set_status(name, version, "candidate",
                        f"test roc_auc={decision['test_metrics']['roc_auc']} f1={decision['test_metrics']['f1']}")
    return version
