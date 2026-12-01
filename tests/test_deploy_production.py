import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize(
    "target, expected_projects",
    [
        ("api", [("pmvl-api", "prj_PHqbt4JGdozkKxvWOYd2XOu0BPLO")]),
        (
            "both",
            [
                ("pmvl-api", "prj_PHqbt4JGdozkKxvWOYd2XOu0BPLO"),
                ("pmvl-web", "prj_MWiSKlWry9GGKJdtGcDgYwpIgiim"),
            ],
        ),
    ],
)
def test_release_targets_only_requested_git_projects(
    monkeypatch, target, expected_projects
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import deploy_production as release

    sha = "a" * 40
    actions = []

    def run(argv, **kwargs):
        if argv[0] == "git":
            if argv[1] == "fetch":
                assert argv[-2:] == [release.REPOSITORY, sha]
        else:
            assert argv == [sys.executable, "scripts/validate_snapshot.py"]
            actions.append("validate")

    def output(argv, **kwargs):
        if argv == ["git", "rev-parse", "HEAD"]:
            return sha
        if argv[0:2] == ["vercel", "api"]:
            assert argv[2] == "/v13/deployments?teamId=team_3YHSijTyd4PI7mceQMkGbcM8"
            payload = json.loads(kwargs["input"])
            assert payload["gitSource"] == {
                "type": "github",
                "repoId": 1313352865,
                "ref": "main",
                "sha": sha,
            }
            assert payload["target"] == "production" and "files" not in payload
            actions.append((payload["name"], payload["project"]))
            return '{"id":"dpl_test"}'
        assert argv[:3] == ["vercel", "inspect", "dpl_test"]
        assert "--format=json" in argv and "--wait" in argv
        return '{"readyState":"READY"}'

    monkeypatch.setenv("DEPLOY_COMMIT", sha)
    monkeypatch.setattr(sys, "argv", ["deploy_production", target])
    monkeypatch.setattr(release.subprocess, "run", run)
    monkeypatch.setattr(release.subprocess, "check_output", output)
    monkeypatch.setattr(
        release, "verify_api", lambda served: actions.append(("verify", served))
    )
    smoke = Mock(return_value=0)
    monkeypatch.setattr(release, "smoke_production", smoke)
    assert release.main() == 0
    assert actions == [
        "validate",
        expected_projects[0],
        ("verify", sha),
        *expected_projects[1:],
    ]
    if target == "both":
        smoke.assert_called_once_with(["--commit", sha, "--wait-minutes", "12"])
    else:
        smoke.assert_not_called()


def test_healthy_production_api_can_have_empty_data(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import deploy_production as release
    import postdeploy_smoke

    sha = "a" * 40
    system = {
        "runtime_mode": "read_only_snapshot",
        "deployment": {"commit_ref": "main"},
    }
    monkeypatch.setattr(release, "_api_commit", lambda _: (sha[:12], system))
    monkeypatch.setattr(postdeploy_smoke, "_get", lambda _: (200, '{"data":null}'))
    release.verify_api(sha)
