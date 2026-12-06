"""Flask inference API (served by Gunicorn in production).

Endpoints: GET /health, GET /model-info, POST /predict, POST /feedback,
GET /monitoring/drift, GET /metrics (Prometheus).

Gunicorn runs ONE worker process with several threads, so all metrics, the
drift window and the feedback window live in one process (Prometheus' default
registry is per-process). Horizontal scaling is done with more containers /
Kubernetes replicas instead of more workers.
Logs never contain feature values: only request ids, counts, status and latency.
"""
import hmac
import json
import logging
import os
import socket
import threading
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path

import pandas as pd
from flask import Flask, g, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from werkzeug.exceptions import HTTPException

from churn.evaluate import compute_metrics
from churn.monitoring import drift_report
from churn.predict import InvalidRequest, ModelBundle

log = logging.getLogger("churn.api")
logging.basicConfig(level=logging.INFO, format='{"time":"%(asctime)s","level":"%(levelname)s","msg":%(message)s}')

MAX_RECORDS = 100

REQUESTS = Counter("churn_http_requests_total", "HTTP requests", ["endpoint", "method", "status"])
LATENCY = Histogram("churn_http_request_duration_seconds", "Request latency", ["endpoint"],
                    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))
PREDICTIONS = Counter("churn_predictions_total", "Predictions served", ["model_version", "predicted"])
DQ_FAILURES = Counter("churn_data_quality_failures_total", "Records rejected by input validation")
MODEL_INFO = Gauge("churn_model_info", "Loaded model (value always 1)", ["model_version", "model_type", "run_id"])
UP = Gauge("churn_model_loaded", "1 when a model is loaded and healthy")
PSI = Gauge("churn_feature_psi", "PSI of recent inputs vs training baseline", ["feature"])
DRIFT = Gauge("churn_drift_detected", "1 when drift detected with enough samples")
DRIFT_N = Gauge("churn_drift_window_samples", "Recent records in the drift window")
FEEDBACK_N = Gauge("churn_feedback_labels", "Labelled feedback records in the window")
FEEDBACK_F1 = Gauge("churn_feedback_f1", "F1 on labelled feedback (window)")
FEEDBACK_AUC = Gauge("churn_feedback_roc_auc", "ROC-AUC on labelled feedback (window)")


class State:
    """In-process monitoring state (bounded memory)."""

    def __init__(self, window: int = 1000):
        self.lock = threading.Lock()
        self.recent = deque(maxlen=window)               # engineered feature rows for drift
        self.predictions = OrderedDict()                  # prediction_id -> probability
        self.feedback = deque(maxlen=window)              # (label, probability)
        self.max_predictions = 20000

    def remember(self, pid: str, proba: float):
        self.predictions[pid] = proba
        while len(self.predictions) > self.max_predictions:
            self.predictions.popitem(last=False)


def create_app(model_dir: str | None = None, params: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024  # reject oversized bodies (413)
    model_dir = model_dir or os.environ.get("MODEL_DIR", "/app/model")
    bundle = ModelBundle.load(model_dir)
    meta = bundle.metadata
    mon = (params or {}).get("monitoring") or {
        "drift_psi_threshold": float(os.environ.get("DRIFT_PSI_THRESHOLD", 0.2)),
        "drift_min_samples": int(os.environ.get("DRIFT_MIN_SAMPLES", 200)),
        "feedback_min_labels": int(os.environ.get("FEEDBACK_MIN_LABELS", 100)),
    }
    api_key = os.environ.get("API_KEY", "")
    feedback_dir = os.environ.get("FEEDBACK_DIR", "")
    state = State()
    MODEL_INFO.labels(bundle.version, meta.get("model_type", "?"), meta.get("run_id", "?")).set(1)
    UP.set(1)

    def authorized() -> bool:
        if not api_key:
            return True
        return hmac.compare_digest(request.headers.get("X-API-Key", ""), api_key)

    def error(status: int, message: str, details=None):
        body = {"error": message, "model_version": bundle.version}
        if details is not None:
            body["details"] = details
        return jsonify(body), status

    def update_drift():
        with state.lock:
            frame = pd.DataFrame(list(state.recent))
        report = drift_report(meta["drift_baseline"], frame, mon["drift_psi_threshold"], mon["drift_min_samples"])
        for feature, value in report["psi"].items():
            PSI.labels(feature).set(value)
        DRIFT.set(1 if report.get("drift_detected") else 0)
        DRIFT_N.set(report["n"])
        return report

    @app.before_request
    def start_timer():
        g.start = time.perf_counter()
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]

    @app.after_request
    def record(response):
        endpoint = request.url_rule.rule if request.url_rule else "unmatched"
        elapsed = time.perf_counter() - g.start
        REQUESTS.labels(endpoint, request.method, response.status_code).inc()
        LATENCY.labels(endpoint).observe(elapsed)
        if endpoint != "/metrics":
            log.info(json.dumps({"request_id": g.request_id, "endpoint": endpoint, "method": request.method,
                                 "status": response.status_code, "ms": round(elapsed * 1000, 1)}))
        response.headers["X-Request-ID"] = g.request_id
        response.headers["X-Model-Version"] = bundle.version
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return error(exc.code, exc.name)

    @app.errorhandler(Exception)
    def unhandled(exc):
        log.error(json.dumps({"request_id": g.get("request_id"), "error": type(exc).__name__}))
        return error(500, "internal server error")

    @app.get("/health")
    def health():
        # instance = pod/container hostname: shows which replica answered (load-balancing demo)
        return jsonify({"status": "ok", "model_loaded": True, "model_version": bundle.version,
                        "instance": socket.gethostname()})

    @app.get("/model-info")
    def model_info():
        keys = ["model_name", "model_version", "model_type", "hyperparams", "run_id", "git_sha", "data_md5",
                "feature_service", "feature_definitions_sha256", "validation_metrics", "test_metrics",
                "threshold", "numeric", "categorical"]
        info = {k: meta.get(k) for k in keys}
        info["image"] = os.environ.get("IMAGE_REF", "unknown")
        return jsonify(info)

    @app.post("/predict")
    def predict():
        if not authorized():
            return error(401, "missing or invalid X-API-Key")
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or "records" not in body:
            return error(400, "body must be JSON: {\"records\": [ {...}, ... ]}")
        records = body["records"]
        if isinstance(records, list) and len(records) > MAX_RECORDS:
            return error(413, f"at most {MAX_RECORDS} records per request")
        try:
            frame = bundle.features_frame(records)
        except InvalidRequest as exc:
            DQ_FAILURES.inc(len(exc.errors) if isinstance(records, list) else 1)
            return error(422, "validation failed", exc.errors)
        cols = meta["numeric"] + meta["categorical"]
        proba = bundle.model.predict_proba(frame[cols])[:, 1]
        threshold = meta.get("threshold", 0.5)
        results = []
        with state.lock:
            for rec, p, row in zip(records, proba, frame[cols].to_dict("records")):
                pid = uuid.uuid4().hex
                state.remember(pid, float(p))
                state.recent.append(row)
                label = bool(p >= threshold)
                PREDICTIONS.labels(bundle.version, str(label).lower()).inc()
                results.append({"prediction_id": pid, "customer_id": rec.get("customer_id"),
                                "churn_probability": round(float(p), 4), "churn": label})
        return jsonify({"model_version": bundle.version, "predictions": results})

    @app.post("/feedback")
    def feedback():
        """Ground-truth label for an earlier prediction: {"prediction_id": "...", "churn": 0|1}."""
        if not authorized():
            return error(401, "missing or invalid X-API-Key")
        body = request.get_json(silent=True) or {}
        pid, label = body.get("prediction_id"), body.get("churn")
        if label not in (0, 1) or isinstance(label, bool):
            return error(422, "churn must be 0 or 1")
        with state.lock:
            proba = state.predictions.get(pid)
            if proba is None:
                return error(404, "unknown prediction_id")
            state.feedback.append((label, proba))
            labels = list(state.feedback)
        FEEDBACK_N.set(len(labels))
        if len(labels) >= mon["feedback_min_labels"] and len({y for y, _ in labels}) == 2:
            m = compute_metrics([y for y, _ in labels], [p for _, p in labels], meta.get("threshold", 0.5))
            FEEDBACK_F1.set(m["f1"])
            FEEDBACK_AUC.set(m["roc_auc"])
        if feedback_dir:  # append-only audit log (ids, label, probability; no input features)
            Path(feedback_dir).mkdir(parents=True, exist_ok=True)
            with open(Path(feedback_dir) / "feedback.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"prediction_id": pid, "churn": label, "probability": proba,
                                     "model_version": bundle.version, "ts": time.time()}) + "\n")
        return jsonify({"status": "recorded", "labels_in_window": len(labels)})

    @app.get("/monitoring/drift")
    def drift():
        return jsonify(update_drift())

    @app.get("/metrics")
    def metrics():
        # Drift is recomputed here (every Prometheus scrape, ~15 s) instead of inside /predict:
        # measured p95 /predict was 675 ms when PSI ran in the request path (p50 40 ms).
        update_drift()
        return generate_latest(), 200, {"Content-Type": CONTENT_TYPE_LATEST}

    return app
