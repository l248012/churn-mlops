"""Kubeflow Pipelines definition (KFP SDK v2).

Graph:  prepare_features -> train_model -> evaluate_model -> [if passed] register_model
                                                           -> [if passed and build requested] request_image_build
Each component is a thin wrapper around src/churn/steps.py and runs in the
churn-ml image (docker/Dockerfile.ml). Artifacts (datasets, model bundle,
decision) are passed between pods through KFP's artifact store (SeaweedFS);
small values (run id, version) are passed as parameters.

Compile:  python pipelines/kubeflow/pipeline.py  (writes churn_pipeline.yaml)
"""
import os
from pathlib import Path
from typing import NamedTuple

from kfp import compiler, dsl, kubernetes
from kfp.dsl import Artifact, Dataset, Input, Metrics, Model, Output

IMAGE = os.environ.get("CHURN_ML_IMAGE", "churn-ml:dev")
# Name of the Kubernetes Secret (created by scripts/setup_local.sh from .env), not a value.
SECRET = "churn-pipeline-env"  # nosec B105
SECRET_KEYS = ["MLFLOW_TRACKING_URI", "MLFLOW_TRACKING_USERNAME", "MLFLOW_TRACKING_PASSWORD",
               "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_ENDPOINT_URL",
               "GITHUB_REPOSITORY", "GITHUB_DISPATCH_TOKEN"]


@dsl.component(base_image=IMAGE, install_kfp_package=False)
def prepare_features(data_uri: str, data_md5: str, extra_data_uri: str, kfp_run_id: str,
                     train: Output[Dataset], validation: Output[Dataset], test: Output[Dataset],
                     report: Output[Artifact]) -> str:
    """Step A: fetch the snapshot Airflow validated, verify it is byte-identical,
    engineer features, Feast historical retrieval + online consistency, split."""
    import json
    import os
    import shutil
    import tempfile

    from churn import steps
    from churn.ingestion import fetch

    work = tempfile.mkdtemp()
    raw = fetch(data_uri, f"{work}/raw.csv")
    if data_md5 and steps.md5_of(raw) != data_md5:
        raise ValueError("fetched data differs from the version Airflow validated")
    if extra_data_uri:
        os.environ["CHURN_EXTRA_DATA"] = str(fetch(extra_data_uri, f"{work}/extra.csv"))
        os.environ["CHURN_EXTRA_DATA_URI"] = extra_data_uri  # recorded with its md5 in provenance
    rep = steps.prepare(raw, f"{work}/out", feast_workdir=f"{work}/feast")
    for name, art in (("train", train), ("validation", validation), ("test", test)):
        shutil.copy(f"{work}/out/{name}.parquet", art.path)
        art.metadata.update(rep["splits"][name])
    with open(report.path, "w") as fh:
        json.dump(rep, fh, indent=2)
    context = {**rep["provenance"], "kfp_run_id": kfp_run_id,
               "extra_data": "simulated" if extra_data_uri else "none",
               "run_name": f"kfp-{kfp_run_id[:8]}"}
    return json.dumps(context)


@dsl.component(base_image=IMAGE, install_kfp_package=False)
def train_model(train: Input[Dataset], validation: Input[Dataset], context: str, model: Output[Model]) -> str:
    """Step B: grid search (one MLflow run per candidate), best model bundle out."""
    import json

    from churn import steps

    result = steps.train(train.path, validation.path, model.path, json.loads(context))
    model.metadata.update({"model_type": result["model_type"], **result["val_metrics"]})
    return result["run_id"]


@dsl.component(base_image=IMAGE, install_kfp_package=False)
def evaluate_model(model: Input[Model], test: Input[Dataset], run_id: str, decision: Output[Artifact],
                   metrics: Output[Metrics]) -> NamedTuple("Eval", passed=bool, summary=str):
    """Step C: held-out test metrics, quality gates, comparison with the champion
    on the same test data; everything logged to MLflow."""
    import shutil
    import tempfile
    from collections import namedtuple

    from churn import steps

    bundle = shutil.copytree(model.path, tempfile.mkdtemp() + "/bundle")
    out = tempfile.mkdtemp()
    result = steps.evaluate(bundle, test.path, run_id, out)
    shutil.copy(f"{out}/decision.json", decision.path)
    for k, v in result["test_metrics"].items():
        metrics.log_metric(f"test_{k}", v)
    summary = (f"passed={result['passed']} gates={result['gate_reasons'] or 'ok'} "
               f"comparison={result['comparison_reasons']}")
    print(summary)
    return namedtuple("Eval", ["passed", "summary"])(result["passed"], summary)


@dsl.component(base_image=IMAGE, install_kfp_package=False)
def register_model(run_id: str, decision: Input[Artifact]) -> str:
    """Step D (part 1): register the eligible model with status=candidate."""
    import json

    from churn import steps

    if not run_id:
        raise RuntimeError("no MLflow run id: MLFLOW_TRACKING_URI is not set in secret churn-pipeline-env")
    version = steps.register(run_id, json.load(open(decision.path)))
    if not version:
        raise RuntimeError("registration requested for a model that did not pass")
    print(f"registered churn-classifier version {version} as candidate")
    return version


@dsl.component(base_image=IMAGE, install_kfp_package=False)
def request_image_build(model_version: str) -> str:
    """Step D (part 2): invoke the controlled GitHub Actions image build (no deploy)."""
    from churn.cicd import request_image_build as dispatch

    result = dispatch(model_version)
    print(result)
    return result


def _configure(task, memory="1Gi", retries=0):
    kubernetes.use_secret_as_env(task, SECRET, {k: k for k in SECRET_KEYS}, optional=True)
    task.set_memory_request("512Mi").set_memory_limit(memory).set_cpu_request("250m").set_cpu_limit("2")
    task.set_caching_options(False)  # every run must re-read data and re-train
    if retries:
        # policy="OnFailure": KFP's bundled Argo config defaults to OnError, which never retries a
        # container that exits non-zero (verified: run a832fa2f = 1 attempt, bedd12ff = 3 attempts).
        task.set_retry(retries, backoff_duration="30s", policy="OnFailure")
    return task


@dsl.pipeline(name="churn-training", description="Churn: features -> train/tune -> evaluate -> register -> build")
def churn_pipeline(data_uri: str, data_md5: str = "", extra_data_uri: str = "", request_build: bool = True):
    prep = _configure(prepare_features(data_uri=data_uri, data_md5=data_md5, extra_data_uri=extra_data_uri,
                                       kfp_run_id=dsl.PIPELINE_JOB_ID_PLACEHOLDER), memory="1536Mi", retries=1)
    train = _configure(train_model(train=prep.outputs["train"], validation=prep.outputs["validation"],
                                   context=prep.outputs["Output"]), memory="1536Mi")
    ev = _configure(evaluate_model(model=train.outputs["model"], test=prep.outputs["test"],
                                   run_id=train.outputs["Output"]), retries=1)
    with dsl.If(ev.outputs["passed"] == True, name="quality-gate-passed"):  # noqa: E712 - KFP condition DSL
        reg = _configure(register_model(run_id=train.outputs["Output"], decision=ev.outputs["decision"]), retries=2)
        with dsl.If(request_build == True, name="build-requested"):  # noqa: E712
            _configure(request_image_build(model_version=reg.output), retries=2)


if __name__ == "__main__":
    out = Path(__file__).with_name("churn_pipeline.yaml")
    compiler.Compiler().compile(churn_pipeline, str(out))
    print(f"compiled {out} (image {IMAGE})")
