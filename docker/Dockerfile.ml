# Image for every Kubeflow Pipelines component (feature engineering, training,
# evaluation, registration). Components call functions in src/churn, so the
# ML code in the pods is exactly the code under test.
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src MLFLOW_DISABLE_AGENT_HINT=1 MPLCONFIGDIR=/tmp/mpl HOME=/home/app
WORKDIR /app

# ml.txt is a fully resolved lock file, so --no-deps installs exactly these versions.
COPY requirements/ml.txt /tmp/ml.txt
# Apply Debian security updates not yet in the upstream base image (Trivy gate).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/* \
    && pip install --no-deps -r /tmp/ml.txt && rm /tmp/ml.txt \
    && useradd --uid 10001 --create-home app

COPY configs/ configs/
COPY feature_store/feature_repo/feature_store.yaml feature_store/feature_repo/features.py feature_store/feature_repo/
COPY src/ src/

# Code version recorded with every MLflow run (passed by the build script).
ARG GIT_SHA=unknown
ENV GIT_SHA=${GIT_SHA}
LABEL org.opencontainers.image.revision=${GIT_SHA} org.opencontainers.image.title="churn-ml"

USER 10001
