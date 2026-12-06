"""Lightweight custom drift and feedback-performance monitoring.

Drift uses the Population Stability Index (PSI) between the training
distribution (baseline, stored inside the model bundle) and recent requests:
    PSI = sum((cur% - base%) * ln(cur% / base%))
Rule of thumb: < 0.1 stable, 0.1-0.2 moderate, > 0.2 significant shift.
"""
import numpy as np
import pandas as pd

EPS = 1e-4  # avoids log(0) for empty bins


def build_baseline(train: pd.DataFrame, numeric: list[str], categorical: list[str], bins: int = 10) -> dict:
    """Bin edges (numeric, training deciles) and category frequencies from training data."""
    base = {"numeric": {}, "categorical": {}}
    for col in numeric:
        edges = np.unique(np.quantile(train[col].astype(float), np.linspace(0, 1, bins + 1)))
        edges[0], edges[-1] = -np.inf, np.inf
        counts, _ = np.histogram(train[col].astype(float), bins=edges)
        base["numeric"][col] = {"edges": [float(e) for e in edges],
                                "freq": (counts / counts.sum()).round(6).tolist()}
    for col in categorical:
        base["categorical"][col] = train[col].value_counts(normalize=True).round(6).to_dict()
    return base


def _psi(base: np.ndarray, cur: np.ndarray) -> float:
    base, cur = np.clip(base, EPS, None), np.clip(cur, EPS, None)
    return float(np.sum((cur - base) * np.log(cur / base)))


def drift_report(baseline: dict, current: pd.DataFrame, threshold: float, min_samples: int) -> dict:
    """Per-feature PSI; drift is only declared with at least min_samples rows."""
    n = len(current)
    report = {"n": n, "threshold": threshold, "min_samples": min_samples, "psi": {},
              "drifted_features": [], "sufficient_samples": n >= min_samples}
    if n == 0:
        return report
    for col, spec in baseline["numeric"].items():
        counts, _ = np.histogram(current[col].astype(float), bins=np.array(spec["edges"]))
        report["psi"][col] = round(_psi(np.array(spec["freq"]), counts / max(counts.sum(), 1)), 4)
    for col, freq in baseline["categorical"].items():
        cats = list(freq)
        cur = current[col].value_counts(normalize=True)
        report["psi"][col] = round(_psi(np.array([freq[c] for c in cats]),
                                        np.array([cur.get(c, 0.0) for c in cats])), 4)
    report["drifted_features"] = sorted(c for c, v in report["psi"].items() if v > threshold)
    report["drift_detected"] = bool(report["sufficient_samples"] and report["drifted_features"])
    report["max_psi"] = max(report["psi"].values())
    return report
