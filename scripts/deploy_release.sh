#!/usr/bin/env bash
# Deploy an APPROVED model version's release image (by immutable digest) to the local Kubernetes
# cluster. Also the rollback command: pass the previous version and its recorded digest.
#   scripts/deploy_release.sh <model_version> <sha256:digest>
# Steps: registry gate (status + digest) -> pull exact digest -> rolling update -> verify the pods
# serve that version -> mark deployed (champion / previous_champion aliases).
# Pulling the private GHCR package needs a GitHub login with read:packages
# (`gh auth refresh -h github.com -s read:packages`).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$1; DIGEST=$2
set -a; . ./.env; set +a
PY=.venv/bin/python
REPO=$($PY scripts/promote.py check --version "$VERSION" --digest "$DIGEST")   # exits non-zero if refused
REF="$REPO@$DIGEST"
gh auth token | docker login ghcr.io -u "$(gh api user -q .login)" --password-stdin >/dev/null
docker pull -q "$REF" >/dev/null
# minikube cannot load an image by digest alone: give it a local tag that encodes version + digest
LOCAL="churn-api:v$VERSION-${DIGEST:7:12}"
docker tag "$REF" "$LOCAL"
scripts/k8s_deploy.sh "$LOCAL" "$REF"
SERVED=$(kubectl --context=churn -n churn-serving exec deploy/churn-api -- \
  python -c "import json,urllib.request; print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/model-info'))['model_version'])")
[ "$SERVED" = "$VERSION" ] || { echo "served version $SERVED != $VERSION"; exit 1; }
$PY scripts/promote.py deployed --version "$VERSION" --digest "$DIGEST"
echo "deployed churn-classifier v$VERSION ($REF)"
