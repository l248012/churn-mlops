"""Shared model loader and prediction logic (Flask API, BentoML, batch scripts).

A model bundle is a directory holding:
  model.joblib   - the fitted sklearn Pipeline (preprocessing + classifier)
  metadata.json  - registry version, run id, Git SHA, data hash, metrics,
                   feature lists, threshold and the drift baseline
Bundles are produced by the training pipeline and baked into the image at
build time; they are trusted artifacts (joblib uses pickle, so never load a
bundle from an untrusted source).
"""
import json
from dataclasses import dataclass
from pathlib import Path

import joblib
import pandas as pd

from churn.features import engineer
from churn.validation import validate_record


class InvalidRequest(ValueError):
    def __init__(self, errors: list):
        super().__init__("invalid request")
        self.errors = errors


@dataclass
class ModelBundle:
    model: object
    metadata: dict

    @classmethod
    def load(cls, path: str | Path) -> "ModelBundle":
        path = Path(path)
        metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        # trusted, image-baked artifact
        model = joblib.load(path / "model.joblib")  # nosec B301
        return cls(model=model, metadata=metadata)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        joblib.dump(self.model, path / "model.joblib")
        (path / "metadata.json").write_text(json.dumps(self.metadata, indent=2, default=str),
                                            encoding="utf-8")
        return path

    @property
    def version(self) -> str:
        return str(self.metadata.get("model_version", "unregistered"))

    def features_frame(self, records: list[dict]) -> pd.DataFrame:
        """Validate raw records and apply the same feature engineering as training."""
        if not isinstance(records, list) or not records:
            raise InvalidRequest(["'records' must be a non-empty list"])
        errors = {i: e for i, r in enumerate(records) if (e := validate_record(r))}
        if errors:
            raise InvalidRequest([{"index": i, "errors": e} for i, e in errors.items()])
        return engineer(pd.DataFrame(records))

    def predict(self, records: list[dict]) -> list[dict]:
        frame = self.features_frame(records)
        cols = self.metadata["numeric"] + self.metadata["categorical"]
        proba = self.model.predict_proba(frame[cols])[:, 1]
        threshold = self.metadata.get("threshold", 0.5)
        return [{"customer_id": r.get("customer_id"),
                 "churn_probability": round(float(p), 4),
                 "churn": bool(p >= threshold)} for r, p in zip(records, proba)]
