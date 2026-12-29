"""Prove production is usable, not merely that Vercel called it READY.

PR #4 shipped with green CI, a successful Vercel build and a deployment marked
READY - and every production API route returned FastAPI's own 404, because the
redeploy exposed changed Vercel rewrite semantics. Nothing noticed until a human
looked.

A build that succeeds says the code compiled. It says nothing about whether the
deployment answers. This script asks.

It also refuses to accept a deployment that is merely *up*: the commit it serves
must be the commit that was pushed. A healthy old deployment answering while the
new one silently failed to replace it is the drift that took a day to spot once
already.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

API_ROUTES = (
    "/health",
    "/system",
    "/opportunities?mode=live",
    "/opportunities/summary?mode=live",
    "/opportunities/funnel?mode=live",
    "/arbitrage?view=actionable",
    "/arbitrage?view=diagnostics",
)
WEB_ROUTES = (
    "/",
    "/system",
    "/arbitrage",
    "/markets",
    "/backtest?mode=demo",
)


class Failure:
    """Categories, so a report says what to do rather than only that it broke."""

    NOT_READY = "deployment not ready"
    COMMIT_MISMATCH = "commit mismatch"
    API_UNAVAILABLE = "API unavailable"
    WEB_UNAVAILABLE = "Web unavailable"
    DISABLED = "deployment disabled"
    UNEXPECTED_STATUS = "unexpected HTTP status"
    UNEXPECTED_404 = "unexpected 404"
    UNEXPECTED_5XX = "unexpected 5xx"
    INVALID_JSON = "invalid JSON"
    DRIFT = "Web/API drift"
    SNAPSHOT_SEMANTICS = "snapshot semantics mismatch"


@dataclass
class SmokeReport:
    expected_commit: str
    api_commit: str = ""
    web_commit: str = ""
    routes: list[dict[str, Any]] = field(default_factory=list)
    parity: bool = False
    snapshot_mode: bool = False
    errors: list[dict[str, str]] = field(default_factory=list)

    def fail(self, category: str, detail: str) -> None:
        self.errors.append({"category": category, "detail": detail})

    def as_dict(self) -> dict[str, Any]:
        return {
            "expected_commit": self.expected_commit,
            "api_commit": self.api_commit,
            "web_commit": self.web_commit,
            "routes": self.routes,
            "parity": self.parity,
            "snapshot_mode": self.snapshot_mode,
            "errors": self.errors,
        }


def _ssl_context() -> ssl.SSLContext:
    """TLS context honouring a custom CA bundle.

    Reused from scripts/smoke_test.py rather than reinvented. A machine behind a
    TLS-inspecting proxy presents a private CA that is not in the default trust
    store, and a plain default context there reports every route as unreachable -
    a smoke check that cries outage on a healthy production is worse than none.

    Verification is never disabled; the bundle is pointed at, not ignored.
    """
    bundle = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    if not bundle:
        local = Path(__file__).resolve().parents[1] / ".venv" / "ca.pem"
        bundle = str(local) if local.exists() else None
    return ssl.create_default_context(cafile=bundle) if bundle else ssl.create_default_context()


def _get(url: str, timeout: int = 45, attempts: int = 4) -> tuple[int, str]:
    """GET with retries for TRANSPORT failures only.

    A 4xx or 5xx is returned immediately: retrying a real defect until it passes
    is how a smoke test becomes decoration.
    """
    context = _ssl_context()
    status, body = 0, ""
    for attempt in range(attempts):
        request = urllib.request.Request(url, headers={"User-Agent": "pmvl-postdeploy/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")[:500]
        except Exception as exc:  # noqa: BLE001 - transport, not the deployment
            status, body = 0, f"{type(exc).__name__}: {exc}"
            if attempt < attempts - 1:
                time.sleep(4 * (attempt + 1))
    return status, body


def _http_failure(status: int, body: str) -> str:
    if status == 402 and "DEPLOYMENT_DISABLED" in body.splitlines():
        return Failure.DISABLED
    if status == 404:
        return Failure.UNEXPECTED_404
    if 500 <= status < 600:
        return Failure.UNEXPECTED_5XX
    return Failure.UNEXPECTED_STATUS


def _system_body(base: str, report: SmokeReport | None) -> str:
    url = f"{base}/system"
    status, body = _get(url)
    if status == 200:
        return body
    # An explicit provider suspension cannot be fixed by polling a pending build.
    # Keep the gate red, report each disabled target and avoid logging raw bodies.
    if report is not None and _http_failure(status, body) == Failure.DISABLED:
        report.routes.append({"url": url, "status": status, "json": None})
        report.fail(Failure.DISABLED, f"{url} returned 402 DEPLOYMENT_DISABLED")
    return ""


def _api_commit(
    base: str, report: SmokeReport | None = None,
) -> tuple[str, dict[str, Any] | None]:
    body = _system_body(base, report)
    try:
        data = json.loads(body)["data"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return "", None
    if not isinstance(data, dict) or not isinstance(data.get("deployment"), dict):
        return "", None
    return str(data["deployment"].get("commit_sha") or ""), data


class _PageText(HTMLParser):
    """Collect displayed text, excluding scripts such as Next.js hydration data."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip_text = False
        self.in_heading = False
        self.headings: list[str] = []
        self.og_titles: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self.skip_text = True
        elif tag == "h1":
            self.in_heading = True
            self.headings.append("")
        elif tag == "meta":
            meta = dict(attrs)
            if meta.get("property") == "og:title":
                self.og_titles.append(meta.get("content") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.skip_text = False
        elif tag == "h1":
            self.in_heading = False

    def handle_data(self, data: str) -> None:
        if not self.skip_text:
            self.parts.append(data)
            if self.in_heading:
                self.headings[-1] += data


def _web_commit(base: str, report: SmokeReport | None = None) -> str:
    """Read the explicitly labelled frontend build SHA from the system page."""
    body = _system_body(base, report)
    if not body:
        return ""
    page = _PageText()
    page.feed(body)
    page.close()
    match = re.search(
        r"\bweb\s+commit\s*:?\s+([0-9a-f]{12})\b", " ".join(page.parts), re.IGNORECASE,
    )
    return match.group(1).lower() if match else ""


def wait_for_commit(api: str, web: str, expected: str, report: SmokeReport, *, minutes: int) -> bool:
    """Poll until BOTH projects serve the pushed commit, or give up loudly."""
    deadline = time.monotonic() + minutes * 60
    short = expected[:12]
    while time.monotonic() < deadline:
        api_sha, _ = _api_commit(api, report)
        web_sha = _web_commit(web, report)
        report.api_commit, report.web_commit = api_sha, web_sha
        if report.errors:
            return False
        if api_sha.startswith(short) and web_sha.startswith(short):
            return True
        print(f"  waiting: api={api_sha[:12] or '-'} web={web_sha[:12] or '-'} want={short}")
        time.sleep(20)

    if not report.api_commit:
        report.fail(Failure.API_UNAVAILABLE, "API never answered /system with a commit")
    elif not report.api_commit.startswith(short):
        report.fail(
            Failure.COMMIT_MISMATCH, f"API serves {report.api_commit[:12]}, expected {short}"
        )
    if not report.web_commit:
        report.fail(Failure.WEB_UNAVAILABLE, "Web never rendered a commit")
    elif not report.web_commit.startswith(short):
        report.fail(
            Failure.COMMIT_MISMATCH, f"Web serves {report.web_commit[:12]}, expected {short}"
        )
    if not report.errors:
        report.fail(Failure.NOT_READY, f"neither project reached {short} in {minutes} minutes")
    return False


def _read_route(url: str, *, expect_json: bool, report: SmokeReport) -> Any:
    """Record transport and content errors, and return the body from this same request."""
    status, body = _get(url)
    entry = {"url": url, "status": status, "json": None}
    report.routes.append(entry)
    print(f"  {status}  {url}")
    if status == 0:
        report.fail(Failure.API_UNAVAILABLE if expect_json else Failure.WEB_UNAVAILABLE,
                    f"{url}: {body[:120]}")
    elif status != 200:
        report.fail(_http_failure(status, body),
                    f"{url} returned {status}")
    elif not expect_json:
        return body
    else:
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            entry["json"] = False
            report.fail(Failure.INVALID_JSON, f"{url} returned non-JSON")
        else:
            entry["json"] = True
            return data
    return None


def check_routes(base: str, routes: tuple[str, ...], *, expect_json: bool, report: SmokeReport) -> None:
    for route in routes:
        _read_route(base + route, expect_json=expect_json, report=report)


def _display_title(raw: str) -> str:
    # Same Markdown decorations removed by apps/web/lib/format.ts::displayTitle.
    title = re.sub(r"\*\*(.+?)\*\*", r"\1", raw)
    title = re.sub(r"__(.+?)__", r"\1", title)
    title = re.sub(r"(^|\s)\*(?!\s)(.+?)\*(?=\s|$|[.,!?])", r"\1\2", title)
    title = re.sub(r"`([^`]+)`", r"\1", title)
    return " ".join(title.split())


def check_market_journey(api: str, web: str, report: SmokeReport) -> None:
    """Follow one catalogue result through its rendered market and cost pages."""
    route = "/markets?mode=live&status=open&has_orderbook=true&limit=1"
    catalog = _read_route(api + route, expect_json=True, report=report)
    try:
        row = catalog["data"][0]
        market_id, title = row["id"], row["title"]
        valid = (catalog["data_mode"] == "live" and row["provenance"] == "live"
                 and type(market_id) is int and market_id > 0
                 and isinstance(title, str) and title.strip())
    except (KeyError, IndexError, TypeError):
        valid = False
    if not valid:
        report.fail(Failure.SNAPSHOT_SEMANTICS, f"{route} returned no valid live market")
        return
    report.routes[-1]["market_id"] = market_id

    expected_title = _display_title(title)
    for side in (None, "yes", "no"):
        cost_route = f"/cost/{market_id}?side={side}&size=10&mode=live"
        api_route = cost_route if side else f"/markets/{market_id}"
        web_route = cost_route if side else f"/market/{market_id}"
        payload = _read_route(api + api_route, expect_json=True, report=report)
        data = payload.get("data") if isinstance(payload, dict) else None
        market = data.get("market") if isinstance(data, dict) else None
        if (not isinstance(market, dict) or type(market.get("id")) is not int
                or market["id"] != market_id or market.get("title") != title
                or payload.get("data_mode") != "live"):
            report.fail(Failure.SNAPSHOT_SEMANTICS, f"{api_route} returned the wrong market or data mode")

        priced = data.get("priced") if isinstance(data, dict) else None
        if side and (type(priced) is not bool or (priced and data.get("side") != side)):
            report.fail(Failure.SNAPSHOT_SEMANTICS, f"{api_route} returned an invalid priced state or side")

        html = _read_route(web + web_route, expect_json=False, report=report)
        if html is None:
            continue
        page = _PageText()
        page.feed(html)
        page.close()
        headings = [" ".join(h.split()) for h in page.headings]
        if expected_title not in headings or "Data temporarily unavailable" in page.parts:
            report.fail(Failure.WEB_UNAVAILABLE, f"{web_route} did not render the selected market")
        if side:
            expected_og = f"{side.upper()} × 10 · {expected_title}"
            if {" ".join(t.split()) for t in page.og_titles} != {expected_og}:
                report.fail(Failure.DRIFT, f"{web_route} has the wrong market, side or size in og:title")
            unpriced = "This contract cannot be priced" in page.parts
            if type(priced) is bool and unpriced == priced:
                report.fail(Failure.DRIFT, f"{web_route} disagrees with the API's priced state")


def check_semantics(data: dict[str, Any] | None, report: SmokeReport) -> None:
    if not data:
        report.fail(Failure.SNAPSHOT_SEMANTICS, "/system produced no data block")
        return
    if data.get("runtime_mode") != "read_only_snapshot":
        report.fail(
            Failure.SNAPSHOT_SEMANTICS, f"runtime_mode is {data.get('runtime_mode')!r}"
        )
    else:
        report.snapshot_mode = True
    if data.get("trading_execution_enabled"):
        report.fail(Failure.SNAPSHOT_SEMANTICS, "trading execution is enabled in production")
    if (data.get("deployment") or {}).get("commit_ref") != "main":
        report.fail(
            Failure.SNAPSHOT_SEMANTICS,
            f"commit_ref is {(data.get('deployment') or {}).get('commit_ref')!r}, expected main",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="https://pmvl-api.vercel.app")
    parser.add_argument("--web", default="https://pmvl-web.vercel.app")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--wait-minutes", type=int, default=10)
    parser.add_argument("--report", default=None)
    args = parser.parse_args(argv)

    report = SmokeReport(expected_commit=args.commit)
    print(f"post-deploy smoke: expecting {args.commit[:12]}")

    deployed = wait_for_commit(args.api, args.web, args.commit, report, minutes=args.wait_minutes)
    if deployed:
        print("both projects serve the pushed commit")
        report.parity = report.api_commit[:12] == report.web_commit[:12]
        if not report.parity:
            report.fail(
                Failure.DRIFT,
                f"api={report.api_commit[:12]} web={report.web_commit[:12]}",
            )
        print("API routes:")
        check_routes(args.api, API_ROUTES, expect_json=True, report=report)
        print("Web routes:")
        check_routes(args.web, WEB_ROUTES, expect_json=False, report=report)
        check_market_journey(args.api, args.web, report)
        _, data = _api_commit(args.api)
        check_semantics(data, report)

    if args.report:
        Path(args.report).write_text(json.dumps(report.as_dict(), indent=2) + "\n")

    if report.errors:
        print("\nPOST-DEPLOY SMOKE FAILED:")
        for error in report.errors:
            print(f"   [{error['category']}] {error['detail']}")
        return 1
    print("\nPOST-DEPLOY SMOKE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
