"""CI only: train a small model on the committed 600-row fixture and write it to build/model/
so the API image can be built, smoke-tested and scanned on every push/PR without registry
credentials. Images built from this bundle are labelled `ci-sample` and are never published."""
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from churn import steps  # noqa: E402
from churn.config import load_params  # noqa: E402

params = copy.deepcopy(load_params())
params["training"]["search_space"] = {
    "random_forest": {"n_estimators": [50], "max_depth": [6], "min_samples_leaf": [5]}}
params["data"]["expected_rows_min"] = 100
out = ROOT / "build" / "model"
with tempfile.TemporaryDirectory() as tmp:
    sample = ROOT / "tests" / "fixtures" / "telco_sample.csv"
    steps.prepare(sample, f"{tmp}/prep", feast_workdir=f"{tmp}/feast", params=params)
    steps.train(f"{tmp}/prep/train.parquet", f"{tmp}/prep/validation.parquet", f"{tmp}/bundle",
                {"git_sha": steps.provenance()["git_sha"]}, params=params)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(f"{tmp}/bundle", out)
meta = json.loads((out / "metadata.json").read_text())
meta.update({"model_name": params["registry"]["model_name"], "model_version": "ci-sample"})
(out / "metadata.json").write_text(json.dumps(meta, indent=2))
print("wrote", out)
