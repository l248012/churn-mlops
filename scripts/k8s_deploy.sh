#!/usr/bin/env bash
# Deploy an API image to the `churn` minikube profile (namespace churn-serving).
# Usage: scripts/k8s_deploy.sh <image>      e.g. churn-api:v3-abc123
# The image (with its baked-in model) is loaded into the cluster; the Deployment is updated
# with a rolling update (maxUnavailable 0), so serving never drops below 2 ready replicas.
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE=$1; IMAGE_REF=${2:-$1}   # optional: the registry@digest the local tag came from
K="kubectl --context=churn"
minikube -p churn image load "$IMAGE"
$K apply -f k8s/api-deployment.yaml -f k8s/api-service.yaml >/dev/null
# API key from .env -> Secret (never written to a manifest)
API_KEY=$(grep -E '^API_KEY=' .env | cut -d= -f2-)
$K -n churn-serving create secret generic churn-api --from-literal=API_KEY="$API_KEY" \
  --dry-run=client -o yaml | $K apply -f - >/dev/null
$K -n churn-serving set image deployment/churn-api api="$IMAGE" >/dev/null
$K -n churn-serving set env deployment/churn-api IMAGE_REF="$IMAGE_REF" >/dev/null
$K -n churn-serving annotate deployment/churn-api kubernetes.io/change-cause="deploy $IMAGE_REF" --overwrite >/dev/null
$K -n churn-serving rollout status deployment/churn-api --timeout=180s
$K -n churn-serving get pods -l app=churn-api -o wide
