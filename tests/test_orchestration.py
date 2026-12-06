"""Retraining trigger logic (incl. loop protection), KFP wait handling and CI dispatch guards."""
import pytest

from churn import orchestration
from churn.cicd import request_image_build
from churn.orchestration import decide_retrain

MON = {"retrain_cooldown_hours": 24, "feedback_min_labels": 100, "feedback_f1_min": 0.45}
NOW = 1_800_000_000.0


def test_drift_triggers():
    assert decide_retrain(1.0, None, None, None, NOW, MON)[0]


def test_no_signal_no_trigger():
    assert decide_retrain(0.0, 0.7, 500, None, NOW, MON) == (False, "no trigger condition met")
    assert not decide_retrain(None, None, None, None, NOW, MON)[0]  # no metrics yet


def test_low_feedback_f1_needs_enough_labels():
    assert decide_retrain(0.0, 0.30, 150, None, NOW, MON)[0]
    assert not decide_retrain(0.0, 0.30, 20, None, NOW, MON)[0]


def test_cooldown_prevents_retraining_loop():
    one_hour_ago = NOW - 3600
    assert decide_retrain(1.0, 0.1, 500, one_hour_ago, NOW, MON) == (False, "cooldown active")
    assert decide_retrain(1.0, None, None, NOW - 25 * 3600, NOW, MON)[0]


def test_wait_run_fails_on_failed_pipeline(monkeypatch):
    class Run:
        state = "FAILED"

    class Client:
        def get_run(self, run_id):
            return Run()

    monkeypatch.setattr(orchestration, "kfp_client", lambda: Client())
    with pytest.raises(RuntimeError, match="FAILED"):
        orchestration.wait_run("abc", poll_s=0)


def test_wait_run_tolerates_transient_errors(monkeypatch):
    states = iter([ConnectionError("blip"), "RUNNING", "SUCCEEDED"])

    class Client:
        def get_run(self, run_id):
            nxt = next(states)
            if isinstance(nxt, Exception):
                raise nxt
            return type("R", (), {"state": nxt})()

    monkeypatch.setattr(orchestration, "kfp_client", lambda: Client())
    assert orchestration.wait_run("abc", poll_s=0) == "SUCCEEDED"


def test_dispatch_rejects_non_numeric_version():
    with pytest.raises(ValueError):
        request_image_build("latest", repo="o/r", token="x")


def test_provenance_records_extra_batch(tmp_path, monkeypatch):
    from churn import steps
    extra = tmp_path / "extra.csv"
    extra.write_text("customer_id,churn\nSIM-1,1\n")
    monkeypatch.setenv("CHURN_EXTRA_DATA", str(extra))
    monkeypatch.setenv("CHURN_EXTRA_DATA_URI", "s3://bucket/feedback/x.csv")
    p = steps.provenance()
    assert p["extra_data_md5"] == steps.md5_of(extra)
    assert p["extra_data_uri"] == "s3://bucket/feedback/x.csv"
