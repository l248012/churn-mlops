#!/usr/bin/env bash
# Build the KFP component image from the committed tree, load it into the `churn`
# minikube profile and recompile the pipeline against that exact tag.
set -euo pipefail
cd "$(dirname "$0")/.."
git diff --quiet HEAD -- src configs feature_store requirements docker/Dockerfile.ml \
  || { echo "commit changes first: the image tag must identify the code"; exit 1; }
SHA=$(git rev-parse HEAD); TAG="churn-ml:${SHA:0:12}"
docker build -q -f docker/Dockerfile.ml --build-arg GIT_SHA="$SHA" -t "$TAG" . >/dev/null
minikube -p churn image load "$TAG"
CHURN_ML_IMAGE="$TAG" .venv/bin/python pipelines/kubeflow/pipeline.py
