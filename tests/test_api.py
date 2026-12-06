"""API tests: valid requests, malformed input, error codes, auth, metrics, feedback."""
import pytest

from serving.app import create_app

pytestmark = pytest.mark.integration


@pytest.fixture()
def client(pipeline_run, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    app = create_app(str(pipeline_run["dir"] / "bundle"),
                     params={"monitoring": {"drift_psi_threshold": 0.2, "drift_min_samples": 20,
                                            "feedback_min_labels": 4}})
    return app.test_client()


def test_health_and_model_info(client):
    assert client.get("/health").json["status"] == "ok"
    info = client.get("/model-info").json
    assert info["model_type"] in {"random_forest", "logistic_regression"}
    assert info["git_sha"] and info["data_md5"] and "numeric" in info


def test_predict_valid(client, record):
    r = client.post("/predict", json={"records": [record]})
    assert r.status_code == 200
    p = r.json["predictions"][0]
    assert 0 <= p["churn_probability"] <= 1 and p["customer_id"] == "TEST-1"
    assert r.headers["X-Model-Version"] == r.json["model_version"]


@pytest.mark.parametrize("body, status", [
    (None, 400), ({"wrong": []}, 400), ({"records": []}, 422), ({"records": "x"}, 422),
])
def test_predict_malformed(client, body, status):
    r = client.post("/predict", json=body) if body is not None else client.post("/predict", data="not json")
    assert r.status_code == status
    assert "error" in r.json


def test_predict_validation_error_details(client, record):
    r = client.post("/predict", json={"records": [record, dict(record, tenure=-3)]})
    assert r.status_code == 422
    assert r.json["details"][0]["index"] == 1


def test_too_many_records_and_unknown_route(client, record):
    assert client.post("/predict", json={"records": [record] * 101}).status_code == 413
    assert client.get("/nope").status_code == 404
    assert client.get("/predict").status_code == 405


def test_api_key_enforced(pipeline_run, record, monkeypatch):
    monkeypatch.setenv("API_KEY", "test-key")
    c = create_app(str(pipeline_run["dir"] / "bundle")).test_client()
    assert c.post("/predict", json={"records": [record]}).status_code == 401
    ok = c.post("/predict", json={"records": [record]}, headers={"X-API-Key": "test-key"})
    assert ok.status_code == 200
    assert c.get("/health").status_code == 200  # probes stay unauthenticated


def test_feedback_and_metrics(client, record):
    preds = client.post("/predict", json={"records": [record] * 4}).json["predictions"]
    for i, p in enumerate(preds):
        assert client.post("/feedback", json={"prediction_id": p["prediction_id"], "churn": i % 2}).status_code == 200
    assert client.post("/feedback", json={"prediction_id": "missing", "churn": 1}).status_code == 404
    assert client.post("/feedback", json={"prediction_id": preds[0]["prediction_id"], "churn": 5}).status_code == 422
    text = client.get("/metrics").data.decode()
    for name in ["churn_http_requests_total", "churn_http_request_duration_seconds", "churn_model_info",
                 "churn_predictions_total", "churn_data_quality_failures_total", "churn_feedback_f1"]:
        assert name in text


def test_drift_endpoint_detects_shift(client, record):
    shifted = dict(record, monthly_charges=119.0, total_charges=119.0, tenure=1)
    client.post("/predict", json={"records": [shifted] * 25})
    rep = client.get("/monitoring/drift").json
    assert rep["sufficient_samples"] and rep["drift_detected"]
