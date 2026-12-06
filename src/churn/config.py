"""Load configs/params.yaml once. CHURN_CONFIG overrides the path (used in containers)."""
import os
from functools import lru_cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=None)
def load_params(path: str | None = None) -> dict:
    path = path or os.environ.get("CHURN_CONFIG", str(REPO_ROOT / "configs" / "params.yaml"))
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def feature_columns(params: dict | None = None) -> list[str]:
    """Columns the model receives (numeric first, then categorical)."""
    f = (params or load_params())["features"]
    return list(f["numeric"]) + list(f["categorical"])
