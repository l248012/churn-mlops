#!/usr/bin/env bash
# Start an API image, check /health, /model-info, a valid and an invalid /predict, then stop it.
# Usage: scripts/smoke_test.sh <image> [expected_model_version]
set -euo pipefail
IMAGE=$1; EXPECTED=${2:-}
KEY="smoke-$RANDOM$RANDOM"
NAME="churn-smoke-$$"
docker run -d --rm --name "$NAME" -e API_KEY="$KEY" -p 127.0.0.1::8000 --read-only --tmpfs /tmp "$IMAGE" >/dev/null
trap 'docker stop "$NAME" >/dev/null 2>&1 || true' EXIT
PORT=$(docker port "$NAME" 8000/tcp | head -1 | cut -d: -f2)
URL="http://127.0.0.1:$PORT"
for i in $(seq 1 30); do curl -fsS "$URL/health" >/dev/null 2>&1 && break; sleep 1; done
curl -fsS "$URL/health"; echo
INFO=$(curl -fsS "$URL/model-info"); echo "$INFO" | head -c 300; echo
if [ -n "$EXPECTED" ]; then
  echo "$INFO" | grep -q "\"model_version\":\"$EXPECTED\"" || { echo "FAIL: expected model_version $EXPECTED"; exit 1; }
fi
DIR=$(cd "$(dirname "$0")/.." && pwd)
code=$(curl -s -o /tmp/smoke_pred.json -w '%{http_code}' -X POST "$URL/predict" -H "X-API-Key: $KEY" \
  -H 'Content-Type: application/json' -d @"$DIR/docs/examples/predict_request.json")
[ "$code" = 200 ] || { echo "FAIL: valid predict returned $code"; exit 1; }
head -c 300 /tmp/smoke_pred.json; echo
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$URL/predict" -H "X-API-Key: $KEY" \
  -H 'Content-Type: application/json' -d '{"records":[{"tenure":-1}]}')
[ "$code" = 422 ] || { echo "FAIL: invalid predict returned $code (want 422)"; exit 1; }
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$URL/predict" -H 'Content-Type: application/json' \
  -d @"$DIR/docs/examples/predict_request.json")
[ "$code" = 401 ] || { echo "FAIL: missing API key returned $code (want 401)"; exit 1; }
echo "SMOKE TEST PASSED for $IMAGE"
