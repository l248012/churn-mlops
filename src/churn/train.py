"""Model construction, training and small grid search on the validation split."""
import itertools
import time
from typing import Callable

import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from churn.evaluate import compute_metrics
from churn.features import build_preprocessor


def build_model(kind: str, hyperparams: dict, numeric: list[str], categorical: list[str],
                seed: int, n_jobs: int) -> Pipeline:
    # class_weight="balanced": churners are ~27% of rows; without it F1 suffers.
    if kind == "logistic_regression":
        clf = LogisticRegression(max_iter=2000, class_weight="balanced", random_state=seed, **hyperparams)
    elif kind == "random_forest":
        clf = RandomForestClassifier(class_weight="balanced", random_state=seed, n_jobs=n_jobs, **hyperparams)
    else:
        raise ValueError(f"unknown model kind {kind}")
    return Pipeline([("preprocess", build_preprocessor(numeric, categorical)), ("model", clf)])


def grid(search_space: dict) -> list[tuple[str, dict]]:
    """Expand {kind: {param: [values]}} into a list of (kind, params) candidates."""
    out = []
    for kind, space in search_space.items():
        keys = sorted(space)
        for values in itertools.product(*(space[k] for k in keys)):
            out.append((kind, dict(zip(keys, values))))
    return out


def tune(train: pd.DataFrame, val: pd.DataFrame, params: dict,
         on_trial: Callable[[dict], None] | None = None) -> dict:
    """Fit every grid candidate on train, score on validation, return the best.

    The test split is never touched here. on_trial receives each trial (used
    to log one MLflow run per candidate).
    """
    f, target = params["features"], params["features"]["target"]
    cols = f["numeric"] + f["categorical"]
    best = None
    for kind, hp in grid(params["training"]["search_space"]):
        start = time.perf_counter()
        model = build_model(kind, hp, f["numeric"], f["categorical"],
                            params["split"]["seed"], params["training"]["n_jobs"])
        model.fit(train[cols], train[target])
        duration = time.perf_counter() - start
        proba = model.predict_proba(val[cols])[:, 1]
        metrics = compute_metrics(val[target], proba, params["evaluation"]["threshold"])
        trial = {"kind": kind, "hyperparams": hp, "model": model,
                 "val_metrics": metrics, "train_seconds": round(duration, 3)}
        if on_trial:
            on_trial(trial)
        if best is None or metrics["roc_auc"] > best["val_metrics"]["roc_auc"]:
            best = trial
    return best
