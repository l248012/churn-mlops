"""Human-controlled model lifecycle in the MLflow registry.

  python scripts/promote.py show
  python scripts/promote.py approve  --version 3 --reason "beats v2 on recall, reviewed plots"
  python scripts/promote.py reject   --version 4 --reason "fairness gap on dependents"
  python scripts/promote.py check    --version 3 --digest sha256:...   (gate only; prints the image repo)
  python scripts/promote.py deployed --version 3 --digest sha256:...   (called by the deploy workflow)

Only `approve` is a human decision; the deploy workflow refuses any version whose status is not
`approved`/`deployed` or whose image digest differs from the one recorded by the build workflow.
`deployed` moves alias champion -> this version and keeps the old one as previous_champion (rollback).
"""
import argparse
import getpass
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from churn import registry  # noqa: E402
from churn.config import load_params  # noqa: E402


def deploy_gate(version: str, status: str | None, recorded_digest: str | None, digest: str) -> None:
    """The single deployment gate: only approved (or already deployed, for rollback) versions,
    and only the exact image digest the build workflow recorded for that version."""
    if status not in ("approved", "deployed"):
        sys.exit(f"refusing: v{version} status is '{status}', not approved")
    if not digest or digest != recorded_digest:
        sys.exit("refusing: digest does not match the image recorded for this version")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["show", "approve", "reject", "check", "deployed", "record-image"])
    ap.add_argument("--version")
    ap.add_argument("--reason", default="")
    ap.add_argument("--digest", default="")
    ap.add_argument("--image", default="")
    a = ap.parse_args()
    reg = load_params()["registry"]
    name, c = reg["model_name"], registry.client()

    if a.action == "show":
        champ = registry.get_alias_version(name, reg["champion_alias"])
        prev = registry.get_alias_version(name, "previous_champion")
        for mv in sorted(c.search_model_versions(f"name = '{name}'"), key=lambda m: int(m.version)):
            marks = [m for m, v in (("CHAMPION", champ), ("previous", prev)) if v and v.version == mv.version]
            run = (mv.run_id or mv.tags.get("run_id", "-"))[:8]
            print(f"v{mv.version:>3} status={mv.tags.get('status', '?'):9} "
                  f"digest={mv.tags.get('image_digest', '-')[:19]} run={run} {' '.join(marks)}")
        return
    if not a.version:
        sys.exit("--version is required")
    mv = c.get_model_version(name, a.version)
    status = mv.tags.get("status")
    who = getpass.getuser()

    if a.action == "approve":
        if status != "candidate":
            sys.exit(f"only candidates can be approved (v{a.version} is '{status}')")
        if not mv.tags.get("image_digest"):
            sys.exit("no image built for this version yet (run the build-model-image workflow first)")
        if not a.reason:
            sys.exit("--reason is required for an approval (audit trail)")
        registry.set_status(name, a.version, "approved", a.reason)
        c.set_model_version_tag(name, a.version, "approved_by", who)
        c.set_model_version_tag(name, a.version, "approved_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    elif a.action == "reject":
        registry.set_status(name, a.version, "rejected", a.reason or "rejected by reviewer")
        c.set_model_version_tag(name, a.version, "rejected_by", who)
    elif a.action == "record-image":  # build workflow: link the immutable image to the version
        c.set_model_version_tag(name, a.version, "image_digest", a.digest)
        c.set_model_version_tag(name, a.version, "image", a.image)
    elif a.action == "check":  # used by deploy scripts/workflows before touching anything
        deploy_gate(a.version, status, mv.tags.get("image_digest"), a.digest)
        print(mv.tags.get("image", ""))
        return
    elif a.action == "deployed":
        deploy_gate(a.version, status, mv.tags.get("image_digest"), a.digest)
        current = registry.get_alias_version(name, reg["champion_alias"])
        if current and current.version != a.version:
            c.set_registered_model_alias(name, "previous_champion", current.version)
            registry.set_status(name, current.version, "approved", f"superseded by v{a.version}")
        c.set_registered_model_alias(name, reg["champion_alias"], a.version)
        registry.set_status(name, a.version, "deployed", f"digest {a.digest}")
    print(f"{name} v{a.version}: {a.action} ok")


if __name__ == "__main__":
    main()
