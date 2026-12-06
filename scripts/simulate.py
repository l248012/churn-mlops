"""SIMULATION tooling for monitoring/retraining demos. Everything produced here is synthetic
and labelled as such; it is derived from the IBM snapshot, never presented as real data.

  traffic : send /predict requests built from dataset rows (optionally drifted) and, for a share
            of them, /feedback with the row's known label (simulated delayed ground truth)
  errors  : send malformed /predict requests (drives the error-rate alert)
  batch   : write a labelled batch (project schema) for retraining; IDs are SIM-<source customer id>

  python scripts/simulate.py traffic --url http://127.0.0.1:5001 --n 300 --drift --feedback 0.5
  python scripts/simulate.py errors  --url http://127.0.0.1:5001 --n 60
  python scripts/simulate.py batch   --n 1500 --out data/feedback/simulated_batch.csv
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from churn.config import load_params  # noqa: E402
from churn.ingestion import load_raw, standardize  # noqa: E402
from churn.features import SIMULATED_PREFIX  # noqa: E402
from churn.validation import REQUEST_FIELDS  # noqa: E402


def dataset(seed: int) -> pd.DataFrame:
    p = load_params()
    raw = ROOT / p["data"]["raw_path"]
    src = raw if raw.exists() else ROOT / "tests" / "fixtures" / "telco_sample.csv"
    return standardize(load_raw(src), p["data"]["snapshot_timestamp"]).sample(frac=1.0, random_state=seed)


def drift(df: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Simulated market shift: higher prices, more short-tenure month-to-month fibre customers."""
    out = df.copy()
    out["monthly_charges"] = (out["monthly_charges"] * rng.uniform(1.3, 1.6, len(out))).clip(upper=999).round(2)
    out["tenure"] = (out["tenure"] * 0.4).astype(int)
    out["total_charges"] = (out["monthly_charges"] * out["tenure"]).round(2)
    out["contract"] = np.where(rng.random(len(out)) < 0.8, "Month-to-month", out["contract"])
    out["internet_service"] = np.where(rng.random(len(out)) < 0.6, "Fiber optic", out["internet_service"])
    fiber = out["internet_service"] == "Fiber optic"
    for col in ["online_security", "online_backup", "device_protection", "tech_support", "streaming_tv",
                "streaming_movies"]:
        out.loc[fiber & (out[col] == "No internet service"), col] = "No"
    return out


def post(url: str, body: dict, key: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-API-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # nosec B310
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["traffic", "errors", "batch"])
    ap.add_argument("--url", default="http://127.0.0.1:5001")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--drift", action="store_true")
    ap.add_argument("--feedback", type=float, default=0.0, help="share of predictions that get a label")
    ap.add_argument("--flip-labels", type=float, default=0.0, help="share of feedback labels inverted")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="data/feedback/simulated_batch.csv")
    a = ap.parse_args()
    if not a.url.startswith(("http://", "https://")):
        sys.exit("url must be http(s)")
    rng = np.random.default_rng(a.seed)
    key = os.environ.get("API_KEY", "")
    df = dataset(a.seed).head(a.n)
    if a.drift or a.mode == "batch":
        df = drift(df, rng)

    if a.mode == "batch":
        p = load_params()
        out = df.copy()
        # keep the link to the source customer: assign_split() puts the copy in the source's split
        out["customer_id"] = SIMULATED_PREFIX + out["customer_id"].astype(str)
        out["event_timestamp"] = pd.Timestamp(p["data"]["snapshot_timestamp"]) + pd.DateOffset(days=30)
        out["source"] = "simulated"
        if a.flip_labels:  # simulated corrupted label feed (e.g. a broken CRM export)
            flip = rng.random(len(out)) < a.flip_labels
            out.loc[flip, "churn"] = 1 - out.loc[flip, "churn"]
            out["source"] = "simulated-corrupted"
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        out.to_csv(a.out, index=False)
        print(f"wrote {len(out)} SIMULATED labelled rows to {a.out} (churn rate {out['churn'].mean():.3f})")
        return

    if a.mode == "errors":
        codes = [post(f"{a.url}/predict", {"records": [{"tenure": -1}]}, key)[0] for _ in range(a.n)]
        print(f"sent {a.n} malformed requests; status codes: {pd.Series(codes).value_counts().to_dict()}")
        return

    sent = labelled = 0
    for start in range(0, len(df), 50):
        chunk = df.iloc[start:start + 50]
        records = [{k: (v.item() if hasattr(v, "item") else v) for k, v in r.items()}
                   for r in chunk[["customer_id", *REQUEST_FIELDS]].to_dict("records")]
        status, body = post(f"{a.url}/predict", {"records": records}, key)
        if status != 200:
            sys.exit(f"/predict returned {status}")
        sent += len(records)
        for pred, label in zip(body["predictions"], chunk["churn"]):
            if rng.random() < a.feedback:
                if rng.random() < a.flip_labels:
                    label = 1 - label
                post(f"{a.url}/feedback", {"prediction_id": pred["prediction_id"], "churn": int(label)}, key)
                labelled += 1
    print(f"sent {sent} predictions ({'DRIFTED' if a.drift else 'baseline'} simulated traffic), "
          f"{labelled} simulated feedback labels")


if __name__ == "__main__":
    main()
