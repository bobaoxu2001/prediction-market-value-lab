"""The post-deploy smoke check must fail on the outage it was written for.

PR #4 shipped with green CI, a successful Vercel build and a READY deployment,
and every production API route returned FastAPI's own 404. A check that only
asked "did the build succeed" would have passed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from postdeploy_smoke import (  # noqa: E402
    API_ROUTES,
    WEB_ROUTES,
    Failure,
    SmokeReport,
    check_market_journey,
    check_routes,
    check_semantics,
)


def _stub(monkeypatch, responses: dict[str, tuple[int, str]]) -> None:
    import postdeploy_smoke

    def fake_get(url: str, timeout: int = 45, attempts: int = 4):  # noqa: ANN202, ARG001
        for suffix, response in responses.items():
            if url.endswith(suffix):
                return response
        return responses.get("*", (200, "{}"))

    monkeypatch.setattr(postdeploy_smoke, "_get", fake_get)


class TestRouteFailuresAreCategorised:
    def test_a_uniform_404_is_caught(self, monkeypatch) -> None:  # noqa: ANN001
        """The exact outage: FastAPI answering, every route missing."""
        _stub(monkeypatch, {"*": (404, '{"detail":"Not Found"}')})
        report = SmokeReport(expected_commit="abc")

        check_routes("https://api", API_ROUTES, expect_json=True, report=report)

        assert len(report.errors) == len(API_ROUTES)
        assert all(e["category"] == Failure.UNEXPECTED_404 for e in report.errors)

    def test_a_5xx_is_categorised_separately(self, monkeypatch) -> None:  # noqa: ANN001
        _stub(monkeypatch, {"*": (503, "upstream error")})
        report = SmokeReport(expected_commit="abc")
        check_routes("https://api", ("/health",), expect_json=True, report=report)
        assert report.errors[0]["category"] == Failure.UNEXPECTED_5XX

    def test_html_where_json_belongs_is_caught(self, monkeypatch) -> None:  # noqa: ANN001
        """A platform error page can return 200 and still be broken."""
        _stub(monkeypatch, {"*": (200, "<!doctype html><title>Error</title>")})
        report = SmokeReport(expected_commit="abc")
        check_routes("https://api", ("/system",), expect_json=True, report=report)
        assert report.errors[0]["category"] == Failure.INVALID_JSON

    def test_a_transport_failure_is_not_a_404(self, monkeypatch) -> None:  # noqa: ANN001
        _stub(monkeypatch, {"*": (0, "TimeoutError")})
        report = SmokeReport(expected_commit="abc")
        check_routes("https://api", ("/health",), expect_json=True, report=report)
        assert report.errors[0]["category"] == Failure.API_UNAVAILABLE

    def test_healthy_routes_produce_no_errors(self, monkeypatch) -> None:  # noqa: ANN001
        _stub(monkeypatch, {"*": (200, '{"ok":true}')})
        report = SmokeReport(expected_commit="abc")
        check_routes("https://api", API_ROUTES, expect_json=True, report=report)
        assert report.errors == []
        assert len(report.routes) == len(API_ROUTES)

    def test_web_failures_are_labelled_web(self, monkeypatch) -> None:  # noqa: ANN001
        _stub(monkeypatch, {"*": (0, "reset")})
        report = SmokeReport(expected_commit="abc")
        check_routes("https://web", WEB_ROUTES, expect_json=False, report=report)
        assert all(e["category"] == Failure.WEB_UNAVAILABLE for e in report.errors)


@pytest.fixture
def journey_responses():
    market = {"id": 9876, "provenance": "live", "title": "Will **A & B** win?"}
    responses = {
        "https://api/markets?mode=live&status=open&has_orderbook=true&limit=1": (
            200, json.dumps({"data_mode": "live", "data": [market]})),
        "https://api/markets/9876": (
            200, json.dumps({"data_mode": "live", "data": {"market": market}})),
        "https://web/market/9876": (200, "<h1>Will A &amp; B win?</h1>"),
    }
    for side in ("yes", "no"):
        route = f"/cost/9876?side={side}&size=10&mode=live"
        # A valid one-sided market prices YES and explains the absence of a NO ask.
        cost = {"market": market, "priced": side == "yes"}
        if cost["priced"]:
            cost["side"] = side
        responses["https://api" + route] = (200, json.dumps({"data_mode": "live", "data": cost}))
        responses["https://web" + route] = (
            200, f'<meta property="og:title" content="{side.upper()} × 10 · Will A &amp; B win?">'
            '<h1>Will A &amp; B win?</h1>'
            + ("" if cost["priced"] else "<p>This contract cannot be priced</p>"),
        )
    return responses


def test_market_journey_follows_current_live_catalogue_once(monkeypatch, journey_responses):
    import postdeploy_smoke

    calls = []
    def get(url):
        calls.append(url)
        return journey_responses[url]

    monkeypatch.setattr(postdeploy_smoke, "_get", get)
    report = SmokeReport(expected_commit="abc")
    check_market_journey("https://api", "https://web", report)
    assert not report.errors
    assert report.routes[0]["market_id"] == 9876
    assert sorted(calls) == sorted(journey_responses)
    assert [r["url"] for r in report.routes] == calls


@pytest.mark.parametrize(("host", "original", "replacement", "category"), [
    ("api", '"id": 9876', '"id": 38', Failure.SNAPSHOT_SEMANTICS),
    ("api", '"priced": true', '"priced": "true"', Failure.SNAPSHOT_SEMANTICS),
    ("api", '"side": "yes"', '"side": "no"', Failure.SNAPSHOT_SEMANTICS),
    ("web", "YES × 10", "NO × 10", Failure.DRIFT),
    ("web", "YES × 10", "YES × 100", Failure.DRIFT),
    ("web", 'Will A &amp; B win?"', 'Contract cost"', Failure.DRIFT),
    ("web", "<h1>Will A &amp; B win?</h1>", "<h1>Wrong market</h1>", Failure.WEB_UNAVAILABLE),
    ("web", "</h1>", "</h1><p>Data temporarily unavailable</p>", Failure.WEB_UNAVAILABLE),
    ("web", "</h1>", "</h1><p>This contract cannot be priced</p>", Failure.DRIFT),
])
def test_market_journey_rejects_false_greens(monkeypatch, journey_responses, host,
                                            original, replacement, category):
    key = f"https://{host}/cost/9876?side=yes&size=10&mode=live"
    status, body = journey_responses[key]
    assert original in body
    journey_responses[key] = status, body.replace(original, replacement)
    _stub(monkeypatch, journey_responses)
    report = SmokeReport(expected_commit="abc")
    check_market_journey("https://api", "https://web", report)
    assert category in [item["category"] for item in report.errors]


@pytest.mark.parametrize("catalog", [
    {"data_mode": "live", "data": []},
    {"data_mode": "demo", "data": [{"id": 7, "provenance": "demo"}]},
    {"data_mode": "live", "data": [{"id": True, "provenance": "live"}]},
])
def test_market_journey_reports_missing_live_selection(monkeypatch, catalog):
    _stub(monkeypatch, {"&limit=1": (200, json.dumps(catalog))})
    report = SmokeReport(expected_commit="abc")
    check_market_journey("https://api", "https://web", report)
    assert len(report.routes) == 1
    assert report.errors[0]["category"] == Failure.SNAPSHOT_SEMANTICS


class TestSnapshotSemantics:
    def _data(self, **overrides):  # noqa: ANN202
        base = {
            "runtime_mode": "read_only_snapshot",
            "trading_execution_enabled": False,
            "deployment": {"commit_ref": "main"},
        }
        base.update(overrides)
        return base

    def test_a_healthy_snapshot_deployment_passes(self) -> None:
        report = SmokeReport(expected_commit="abc")
        check_semantics(self._data(), report)
        assert report.errors == []
        assert report.snapshot_mode is True

    def test_a_non_snapshot_runtime_mode_fails(self) -> None:
        report = SmokeReport(expected_commit="abc")
        check_semantics(self._data(runtime_mode="continuous_live_pipeline"), report)
        assert any(e["category"] == Failure.SNAPSHOT_SEMANTICS for e in report.errors)

    def test_trading_execution_enabled_in_production_fails(self) -> None:
        """This platform has no execution path; production claiming otherwise is
        a red alert, not a warning."""
        report = SmokeReport(expected_commit="abc")
        check_semantics(self._data(trading_execution_enabled=True), report)
        assert any("trading execution" in e["detail"] for e in report.errors)

    def test_a_non_main_ref_fails(self) -> None:
        report = SmokeReport(expected_commit="abc")
        check_semantics(self._data(deployment={"commit_ref": "some-branch"}), report)
        assert any("commit_ref" in e["detail"] for e in report.errors)

    def test_a_missing_data_block_fails(self) -> None:
        report = SmokeReport(expected_commit="abc")
        check_semantics(None, report)
        assert report.errors


class TestWebCommit:
    @pytest.mark.parametrize("html", [
        "<div>API commit</div><div>abcdef123456</div>",
        "<script>Web commit abcdef123456</script><p>API commit abcdef123456</p>",
        "<p>Web commit</p><p>—</p><p>API commit abcdef123456</p>",
    ])
    def test_missing_web_sha_cannot_be_replaced_by_an_api_sha(self, monkeypatch, html):
        import postdeploy_smoke

        _stub(monkeypatch, {"/system": (200, html)})
        assert postdeploy_smoke._web_commit("https://web") == ""

    def test_mismatched_web_and_api_commits_are_read_independently(self, monkeypatch):
        import postdeploy_smoke

        html = "<p>API commit abcdef123456</p><p>Web commit 012345abcdef</p>"
        _stub(monkeypatch, {"/system": (200, html)})
        assert postdeploy_smoke._web_commit("https://web") == "012345abcdef"

    def test_reads_the_rendered_metric_across_tags(self, monkeypatch):
        import postdeploy_smoke

        html = (
            '<div><div class="metric-label">WEB COMMIT</div>'
            '<div class="metric-value "><span>ABCDEF123456</span></div></div>'
        )
        _stub(monkeypatch, {"/system": (200, html)})
        assert postdeploy_smoke._web_commit("https://web") == "abcdef123456"


class TestCommitPolling:
    def test_disabled_targets_fail_immediately_with_evidence(self, monkeypatch, tmp_path):
        import postdeploy_smoke

        _stub(monkeypatch, {"*": (402, "Payment required\n\nDEPLOYMENT_DISABLED\n\nrequest-id")})
        monkeypatch.setattr(postdeploy_smoke.time, "sleep", lambda _: pytest.fail("unexpected retry"))
        output = tmp_path / "smoke.json"
        result = postdeploy_smoke.main([
            "--api", "https://api", "--web", "https://web",
            "--commit", "abc123abc123ff", "--report", str(output),
        ])
        assert result == 1
        report = json.loads(output.read_text())
        assert [r["url"] for r in report["routes"]] == ["https://api/system", "https://web/system"]
        assert [e["category"] for e in report["errors"]] == [Failure.DISABLED] * 2
        assert "request-id" not in output.read_text()
        assert not report["parity"]

    @pytest.mark.parametrize("body", ["null", '{"data":null}', '{"data":{"deployment":true}}'])
    def test_malformed_status_never_claims_a_commit(self, monkeypatch, body):
        import postdeploy_smoke

        _stub(monkeypatch, {"*": (200, body)})
        assert postdeploy_smoke._api_commit("https://api") == ("", None)

    def test_unrelated_402_is_not_a_provider_suspension(self, monkeypatch):
        _stub(monkeypatch, {"*": (402, "payment required")})
        report = SmokeReport(expected_commit="abc")
        check_routes("https://api", ("/system",), expect_json=True, report=report)
        assert report.errors[0]["category"] == Failure.UNEXPECTED_STATUS

    def test_it_fails_when_the_commit_never_arrives(self, monkeypatch) -> None:  # noqa: ANN001
        """A healthy OLD deployment answering while the new one silently failed to
        replace it is drift, not health."""
        import postdeploy_smoke

        monkeypatch.setattr(postdeploy_smoke, "_api_commit", lambda base, report: ("old000000000", {}))
        monkeypatch.setattr(postdeploy_smoke, "_web_commit", lambda base, report: "old000000000")
        monkeypatch.setattr(postdeploy_smoke.time, "sleep", lambda s: None)

        report = SmokeReport(expected_commit="new111111111")
        # A short but non-zero window, so the poll body runs at least once and the
        # observed commits are recorded before the deadline expires.
        ok = postdeploy_smoke.wait_for_commit(
            "a", "w", "new111111111", report, minutes=0.001
        )

        assert ok is False
        assert report.api_commit == "old000000000"
        assert any(e["category"] == Failure.COMMIT_MISMATCH for e in report.errors)

    def test_it_succeeds_when_both_serve_the_pushed_commit(self, monkeypatch) -> None:  # noqa: ANN001
        import postdeploy_smoke

        monkeypatch.setattr(postdeploy_smoke, "_api_commit", lambda base, report: ("abc123abc123ff", {}))
        monkeypatch.setattr(postdeploy_smoke, "_web_commit", lambda base, report: "abc123abc123")

        report = SmokeReport(expected_commit="abc123abc123ff")
        assert postdeploy_smoke.wait_for_commit("a", "w", "abc123abc123ff", report, minutes=1)


class TestReportShape:
    def test_the_report_carries_every_required_field(self) -> None:
        payload = SmokeReport(expected_commit="abc").as_dict()
        for field in ("expected_commit", "api_commit", "web_commit", "routes", "parity", "snapshot_mode", "errors"):
            assert field in payload, field
        json.dumps(payload)
