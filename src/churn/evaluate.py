"""Metrics, quality gates, champion comparison, fairness slices and plots."""
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score, precision_score,
                             recall_score, roc_auc_score, roc_curve)


def compute_metrics(y_true, proba, threshold: float = 0.5) -> dict:
    y_true = np.asarray(y_true)
    pred = (np.asarray(proba) >= threshold).astype(int)
    return {
        "roc_auc": round(float(roc_auc_score(y_true, proba)), 4),
        "f1": round(float(f1_score(y_true, pred, zero_division=0)), 4),
        "precision": round(float(precision_score(y_true, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, pred, zero_division=0)), 4),
        "accuracy": round(float(accuracy_score(y_true, pred)), 4),
    }


def check_gates(metrics: dict, gates: dict) -> tuple[bool, list[str]]:
    """Absolute quality gates. Returns (passed, reasons for failure)."""
    reasons = []
    if metrics["roc_auc"] < gates["roc_auc_min"]:
        reasons.append(f"roc_auc {metrics['roc_auc']} < {gates['roc_auc_min']}")
    if metrics["f1"] < gates["f1_min"]:
        reasons.append(f"f1 {metrics['f1']} < {gates['f1_min']}")
    return not reasons, reasons


def compare_to_champion(candidate: dict, champion: dict | None, rule: dict) -> tuple[bool, list[str]]:
    """Non-regression: both metric dicts must come from the SAME evaluation data.

    The candidate may be slightly worse (bounded tolerance) so that harmless
    noise does not block retraining on fresher data; anything worse is rejected.
    """
    if champion is None:
        return True, ["no champion deployed yet"]
    reasons = []
    if candidate["roc_auc"] < champion["roc_auc"] - rule["roc_auc_max_drop"]:
        reasons.append(f"roc_auc regressed {champion['roc_auc']} -> {candidate['roc_auc']}")
    if candidate["f1"] < champion["f1"] - rule["f1_max_drop"]:
        reasons.append(f"f1 regressed {champion['f1']} -> {candidate['f1']}")
    return not reasons, reasons


def subgroup_metrics(df: pd.DataFrame, proba, target: str, groups: list[str], threshold: float) -> dict:
    """Per-group recall/F1 for sensitive attributes (fairness reporting only)."""
    out = {}
    for g in groups:
        if g not in df:
            continue
        for value, idx in df.groupby(g).groups.items():
            mask = df.index.isin(idx)
            y = df.loc[mask, target]
            if y.nunique() < 2:
                continue
            m = compute_metrics(y, np.asarray(proba)[mask], threshold)
            out[f"{g}={value}"] = {"n": int(mask.sum()), "recall": m["recall"], "f1": m["f1"]}
    return out


def save_plots(y_true, proba, threshold: float, out_dir: str | Path) -> list[Path]:
    import matplotlib
    matplotlib.use("Agg")  # headless: works inside pods/CI
    import matplotlib.pyplot as plt

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fpr, tpr, _ = roc_curve(y_true, proba)
    fig, ax = plt.subplots(figsize=(4, 4))
    ax.plot(fpr, tpr, label=f"AUC={roc_auc_score(y_true, proba):.3f}")
    ax.plot([0, 1], [0, 1], "--", color="grey")
    ax.set_xlabel("False positive rate")
    ax.set_ylabel("True positive rate")
    ax.legend()
    roc_path = out_dir / "roc_curve.png"
    fig.tight_layout()
    fig.savefig(roc_path)
    plt.close(fig)

    cm = confusion_matrix(y_true, (np.asarray(proba) >= threshold).astype(int))
    fig, ax = plt.subplots(figsize=(3.5, 3.5))
    ax.imshow(cm, cmap="Blues")
    for (i, j), v in np.ndenumerate(cm):
        ax.text(j, i, str(v), ha="center", va="center")
    ax.set_xticks([0, 1], ["stay", "churn"])
    ax.set_yticks([0, 1], ["stay", "churn"])
    ax.set_xlabel("Predicted")
    ax.set_ylabel("Actual")
    cm_path = out_dir / "confusion_matrix.png"
    fig.tight_layout()
    fig.savefig(cm_path)
    plt.close(fig)
    return [roc_path, cm_path]
