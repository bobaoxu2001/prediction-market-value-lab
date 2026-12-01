"""Release the API alone or both production projects from one GitHub commit."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from postdeploy_smoke import (
    SmokeReport,
    _api_commit,
    check_routes,
    check_semantics,
    main as smoke_production,
)
from smoke_test import API_CHECKS

REPOSITORY = "https://github.com/bobaoxu2001/prediction-market-value-lab.git"
REPOSITORY_ID = 1313352865
TEAM_ID = "team_3YHSijTyd4PI7mceQMkGbcM8"
PROJECTS = {
    "pmvl-api": "prj_PHqbt4JGdozkKxvWOYd2XOu0BPLO",
    "pmvl-web": "prj_MWiSKlWry9GGKJdtGcDgYwpIgiim",
}
API_URL = "https://pmvl-api.vercel.app"


def deploy(source: Path, project: str, sha: str) -> None:
    payload = {
        "name": project,
        "project": PROJECTS[project],
        "target": "production",
        "gitSource": {
            "type": "github",
            "repoId": REPOSITORY_ID,
            "ref": "main",
            "sha": sha,
        },
    }
    print(f"Deploying {project} from {sha}", flush=True)
    result = subprocess.check_output(
        [
            "vercel",
            "api",
            f"/v13/deployments?teamId={TEAM_ID}",
            "--method",
            "POST",
            "--input",
            "-",
            "--raw",
        ],
        input=json.dumps(payload),
        text=True,
        cwd=source,
    )
    deployment_id = json.loads(result)["id"]
    state = json.loads(
        subprocess.check_output(
            [
                "vercel",
                "inspect",
                deployment_id,
                "--scope",
                TEAM_ID,
                "--wait",
                "--timeout",
                "12m",
                "--format=json",
            ],
            text=True,
            cwd=source,
        )
    )["readyState"]
    if state != "READY":
        raise SystemExit(f"{project} deployment {deployment_id} is {state}")


def verify_api(sha: str) -> None:
    deadline = time.monotonic() + 120
    while True:
        served, data = _api_commit(API_URL)
        if served in (sha, sha[:12]):
            break
        if time.monotonic() >= deadline:
            raise SystemExit(f"Production API serves {served!r}, expected {sha}")
        time.sleep(5)
    report = SmokeReport(expected_commit=sha)
    check_semantics(data, report)
    # A valid snapshot can have empty recommendation lists or no settled case study.
    routes = tuple(path for path, _ in API_CHECKS)
    check_routes(API_URL, routes, expect_json=True, report=report)
    if report.errors:
        raise SystemExit("\n".join(error["detail"] for error in report.errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projects", choices=("api", "both"))
    args = parser.parse_args()
    requested = os.environ.get("DEPLOY_COMMIT", "")
    if requested and not re.fullmatch("[0-9a-fA-F]{40}", requested):
        parser.error("DEPLOY_COMMIT must be a full Git commit SHA")

    # Fetch the hosted revision once. Its tracked files are the inputs to both
    # the snapshot validator and Vercel's remote Git build.
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp)
        subprocess.run(["git", "init", "--quiet"], check=True, cwd=source)
        subprocess.run(
            [
                "git",
                "fetch",
                "--quiet",
                "--depth=1",
                REPOSITORY,
                requested or "refs/heads/main",
            ],
            check=True,
            cwd=source,
        )
        subprocess.run(
            ["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"],
            check=True,
            cwd=source,
        )
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=source
        ).strip()
        subprocess.run(
            [sys.executable, "scripts/validate_snapshot.py"], check=True, cwd=source
        )
        deploy(source, "pmvl-api", sha)
        verify_api(sha)
        if args.projects == "both":
            deploy(source, "pmvl-web", sha)
            return smoke_production(["--commit", sha, "--wait-minutes", "12"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
