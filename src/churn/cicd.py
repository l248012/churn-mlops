"""Invoke the GitHub Actions image-build workflow for a registered candidate.

Uses a fine-grained token restricted to this repository with only
"Actions: read and write" permission (GITHUB_DISPATCH_TOKEN). Building an
image does NOT deploy it: deployment is a separate, human-approved workflow.
"""
import json
import os
import urllib.request


def request_image_build(model_version: str, repo: str | None = None, workflow: str = "build-model-image.yml",
                        ref: str = "main", token: str | None = None) -> str:
    repo = repo or os.environ["GITHUB_REPOSITORY"]
    token = token or os.environ["GITHUB_DISPATCH_TOKEN"]
    if not model_version.isdigit():
        raise ValueError("model_version must be a registry version number")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches",
        data=json.dumps({"ref": ref, "inputs": {"model_version": model_version}}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"},
        method="POST")
    # fixed https URL
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310
        if resp.status != 204:
            raise RuntimeError(f"dispatch failed with HTTP {resp.status}")
    return f"{repo}:{workflow}@{ref} model_version={model_version}"
