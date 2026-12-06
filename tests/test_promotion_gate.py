"""The deployment gate cannot be passed by an unapproved version or a different image digest."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("promote", Path(__file__).resolve().parents[1] / "scripts" / "promote.py")
promote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(promote)

D = "sha256:" + "a" * 64


@pytest.mark.parametrize("status", ["candidate", "rejected", None, ""])
def test_unapproved_status_refused(status):
    with pytest.raises(SystemExit, match="not approved"):
        promote.deploy_gate("3", status, D, D)


@pytest.mark.parametrize("digest", ["", "sha256:" + "b" * 64, D.upper()])
def test_mismatched_digest_refused(digest):
    with pytest.raises(SystemExit, match="digest does not match"):
        promote.deploy_gate("3", "approved", D, digest)


def test_missing_recorded_digest_refused():
    with pytest.raises(SystemExit, match="digest does not match"):
        promote.deploy_gate("3", "approved", None, "")


@pytest.mark.parametrize("status", ["approved", "deployed"])
def test_approved_matching_digest_passes(status):
    promote.deploy_gate("3", status, D, D)
