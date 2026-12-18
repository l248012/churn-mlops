#!/bin/bash
# Runs ON the EC2 instance, sent by the deploy workflow through SSM Run Command (no SSH).
#   remote_deploy.sh <region> <ecr_image@sha256:digest> <model_version>
# Pulls the exact image digest, replaces the running container, then verifies the served model version.
# Container logs go to CloudWatch Logs (/churn-mlops/api) through Docker's awslogs driver.
set -euo pipefail
REGION=$1; REF=$2; VERSION=$3
REGISTRY=${REF%%/*}

aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
docker pull -q "$REF" >/dev/null
# API key lives in SSM Parameter Store (SecureString); never in the image, the workflow or the logs
API_KEY=$(aws ssm get-parameter --region "$REGION" --name /churn-mlops/api-key --with-decryption \
  --query Parameter.Value --output text)

PREVIOUS=$(docker inspect --format '{{.Config.Image}}' churn-api 2>/dev/null || true)
docker rm -f churn-api >/dev/null 2>&1 || true
docker run -d --name churn-api --restart unless-stopped -p 8000:8000 \
  --read-only --tmpfs /tmp --memory 768m \
  -e API_KEY="$API_KEY" -e IMAGE_REF="$REF" \
  --log-driver awslogs --log-opt awslogs-region="$REGION" --log-opt awslogs-group=/churn-mlops/api \
  --log-opt awslogs-stream="churn-api-v$VERSION-$(date +%Y%m%dT%H%M%S)" \
  "$REF" >/dev/null

for _ in $(seq 1 40); do curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1 && break; sleep 2; done
SERVED=$(curl -fsS http://127.0.0.1:8000/model-info | python3 -c "import json,sys; print(json.load(sys.stdin)['model_version'])")
if [ "$SERVED" != "$VERSION" ]; then
  echo "FAIL: serving version '$SERVED', expected $VERSION (previous image: ${PREVIOUS:-none})"
  exit 1
fi
echo "OK: v$VERSION serving from $REF (previous image: ${PREVIOUS:-none})"
