"""Put exactly one model bundle into build/model/ before `docker build -f docker/Dockerfile.api`.

  python scripts/fetch_model.py --version 3          # from the MLflow registry (CI / release)
  python scripts/fetch_model.py --from-dir PATH      # local dev bundle (never used for releases)

The registry name/version are written into metadata.json so /model-info and the
image label always identify the model that is baked in.
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from churn.config import load_params  # noqa: E402

OUT = ROOT / "build" / "model"


def main() -> None:
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--version", help="registered model version number")
    src.add_argument("--from-dir", help="local bundle directory (development only)")
    ap.add_argument("--require-status", default="", help="fail unless the version has this status tag")
    args = ap.parse_args()
    name = load_params()["registry"]["model_name"]

    if OUT.exists():
        shutil.rmtree(OUT)
    if args.version:
        from churn import registry
        mv = registry.client().get_model_version(name, args.version)
        status = mv.tags.get("status", "")
        if args.require_status and status not in args.require_status.split(","):
            sys.exit(f"model {name} v{args.version} has status '{status}', required {args.require_status}")
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(registry.download_bundle(name, args.version, tmp), OUT)
        extra = {"model_name": name, "model_version": str(args.version), "registry_status_at_build": status}
    else:
        shutil.copytree(args.from_dir, OUT)
        extra = {"model_name": name, "model_version": "dev-local"}
    meta_path = OUT / "metadata.json"
    meta = json.loads(meta_path.read_text())
    meta.update(extra)
    meta_path.write_text(json.dumps(meta, indent=2))
    print(json.dumps({k: meta.get(k) for k in ("model_name", "model_version", "model_type", "run_id", "git_sha")}))


if __name__ == "__main__":
    main()
