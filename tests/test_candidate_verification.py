"""The publish job re-checks a candidate it did not build.

Checking again is not redundancy for its own sake. The two jobs run on different
machines, the artefact travels through GitHub's artifact store between them, and
the publish job holds a write token the research job does not. Anything that
trusts an upstream job's word about an artefact it is about to commit cannot
detect a mismatch between what was validated and what arrived.

The parent check is the subtle one: if another publication landed while this run
was computing, promoting this candidate would silently discard it.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages/shared/src"))

from pmvl_shared.manifest import sha256_of  # noqa: E402
from pmvl_shared.snapshot_artifact import (  # noqa: E402
    CURRENT_SNAPSHOT_SCHEMA_REVISION,
)

from verify_candidate import check  # noqa: E402


@pytest.fixture()
def candidate(tmp_path):  # noqa: ANN001, ANN201
    db = tmp_path / "candidate.db"
    db.write_bytes(b"CANDIDATE DATABASE BYTES")
    manifest = tmp_path / "candidate.manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "snapshot_id": "cand-1",
                "code_commit_sha": "9c0da76be9e9",
                "schema_version": CURRENT_SNAPSHOT_SCHEMA_REVISION,
                "model_version": "ensemble-v1.0.0",
                "parser_version": "1.0.0",
                "generated_at": "2026-07-29T10:00:00Z",
                "source_commit_sha": "9c0da76be9e9",
                "sha256": sha256_of(db),
                "file_size_bytes": db.stat().st_size,
                "validation_status": "passed",
                "release_status": "held",
                "parent_snapshot_id": "parent-1",
                "parent_snapshot_sha256": "abc123",
            }
        )
    )
    return db, manifest


@pytest.fixture()
def published(tmp_path):  # noqa: ANN001, ANN201
    path = tmp_path / "published.manifest.json"
    path.write_text(json.dumps({"snapshot_id": "parent-1"}))
    return path


@pytest.fixture()
def full_run(candidate, tmp_path, monkeypatch):
    db, manifest = candidate
    db.unlink()
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""
            CREATE TABLE markets (id, platform, provenance, status, accepting_orders, close_time);
            CREATE TABLE orderbook_snapshots (id, market_id, observed_at, source_timestamp, provenance);
            CREATE TABLE orderbook_levels (snapshot_id, is_ask, side, price, size);
            INSERT INTO markets VALUES (1, 'kalshi', 'live', 'open', 1, NULL),
                                       (2, 'polymarket', 'live', 'open', 1, NULL);
            INSERT INTO orderbook_snapshots VALUES
                (1, 1, '2026-12-01 01:22:00', NULL, 'live'),
                (2, 2, '2026-12-01 01:24:00', '2026-12-01 01:23:20', 'live');
            INSERT INTO orderbook_levels VALUES (1, 1, 'yes', '0.45', '2'),
                                                (2, 1, 'no', '0.8', '4');
        """)
    meta = json.loads(manifest.read_text())
    meta.update(sha256=sha256_of(db), file_size_bytes=db.stat().st_size)
    manifest.write_text(json.dumps(meta))
    report = tmp_path / "run-report.json"
    report.write_text(json.dumps({
        "publication_eligible": True,
        "scope_kind": "full",
        "run_started_at": "2026-12-01T01:20:00Z",
        "run_finished_at": "2026-12-01T01:25:00Z",
        "publication_quote_evidence": {
            "kalshi": {"market_count": 1, "latest_observed_at": "2026-12-01T01:22:00Z"},
            "polymarket": {"market_count": 1, "latest_observed_at": "2026-12-01T01:24:00Z"},
        },
    }))
    monkeypatch.setattr("verify_candidate.utcnow", lambda: datetime(
        2026, 12, 1, 1, 30, tzinfo=timezone.utc
    ))
    return db, manifest, report


class TestAGoodCandidatePasses:
    def test_no_problems(self, full_run, published):
        db, manifest, report = full_run
        assert check(db, manifest, published, run_report=report) == []


@pytest.mark.parametrize("mutation, expected", [
    ("UPDATE markets SET provenance='demo' WHERE id=2", "polymarket: no usable"),
    ("UPDATE orderbook_snapshots SET provenance='fixture' WHERE id=2", "polymarket: no usable"),
    ("UPDATE markets SET status='settled' WHERE id=2", "polymarket: no usable"),
    ("UPDATE markets SET close_time='2026-11-30' WHERE id=2", "polymarket: no usable"),
    ("UPDATE markets SET accepting_orders=0 WHERE id=2", "polymarket: no usable"),
    ("UPDATE orderbook_levels SET size='0' WHERE snapshot_id=2", "polymarket: no usable"),
    ("UPDATE orderbook_levels SET is_ask=0 WHERE snapshot_id=2", "polymarket: no usable"),
    ("UPDATE orderbook_snapshots SET observed_at='2026-11-30' WHERE id=2", "polymarket: no usable"),
    ("UPDATE orderbook_snapshots SET observed_at='2026-12-02' WHERE id=2", "polymarket: usable order book has a future"),
    ("UPDATE orderbook_snapshots SET source_timestamp='2026-11-30' WHERE id=2", "polymarket: no usable"),
])
def test_publish_rechecks_each_venue_from_candidate(full_run, published, mutation, expected):
    db, manifest, report = full_run
    with closing(sqlite3.connect(db)) as con:
        con.execute(mutation)
        con.commit()
    meta = json.loads(manifest.read_text())
    meta.update(sha256=sha256_of(db), file_size_bytes=db.stat().st_size)
    manifest.write_text(json.dumps(meta))
    problems = check(db, manifest, published, run_report=report)
    assert any(expected in issue for issue in problems)


def test_publish_rejects_smoke_even_with_current_data(full_run, published):
    db, manifest, report = full_run
    data = json.loads(report.read_text())
    data["scope_kind"] = "smoke"
    report.write_text(json.dumps(data))
    assert any("full run" in issue for issue in check(db, manifest, published, run_report=report))


def test_publish_rejects_edited_venue_evidence(full_run, published):
    db, manifest, report = full_run
    data = json.loads(report.read_text())
    data["publication_quote_evidence"]["kalshi"]["market_count"] = 20
    report.write_text(json.dumps(data))
    assert any("differs from the candidate" in issue
               for issue in check(db, manifest, published, run_report=report))


def test_publish_rejects_delayed_candidate(full_run, published, monkeypatch):
    monkeypatch.setattr("verify_candidate.utcnow", lambda: datetime(
        2026, 12, 1, 3, 30, tzinfo=timezone.utc
    ))
    db, manifest, report = full_run
    problems = check(db, manifest, published, run_report=report)
    assert any("two hours old" in issue for issue in problems)


def test_publish_rejects_missing_report(full_run, published):
    db, manifest, _ = full_run
    assert any("requires a full run report" in issue for issue in check(db, manifest, published))


class TestTamperingIsCaught:
    def test_modified_bytes_fail_the_checksum(self, candidate, published) -> None:  # noqa: ANN001
        db, manifest = candidate
        db.write_bytes(db.read_bytes() + b"TAMPERED IN TRANSIT")

        problems = check(db, manifest, published)
        assert any("checksum" in p for p in problems)

    def test_a_mismatched_declared_checksum_is_caught(
        self, candidate, published, monkeypatch  # noqa: ANN001
    ) -> None:
        """The artefact that arrived must be the artefact that was validated."""
        db, manifest = candidate
        monkeypatch.setenv("EXPECTED_CANDIDATE_SHA", "0" * 64)

        problems = check(db, manifest, published)
        assert any("does not match the research job's declared" in p for p in problems)

    def test_a_mismatched_snapshot_id_is_caught(
        self, candidate, published, monkeypatch  # noqa: ANN001
    ) -> None:
        db, manifest = candidate
        monkeypatch.setenv("EXPECTED_CANDIDATE_ID", "some-other-candidate")

        problems = check(db, manifest, published)
        assert any("snapshot_id" in p for p in problems)


class TestReleaseStatusMustBeHeld:
    def test_an_already_published_candidate_is_rejected(
        self, candidate, published  # noqa: ANN001
    ) -> None:
        """It would be asserting a publication that has not happened."""
        db, manifest = candidate
        data = json.loads(manifest.read_text())
        data["release_status"] = "published"
        manifest.write_text(json.dumps(data))

        problems = check(db, manifest, published)
        assert any("release_status" in p for p in problems)

    def test_an_unvalidated_candidate_is_rejected(self, candidate, published) -> None:  # noqa: ANN001
        db, manifest = candidate
        data = json.loads(manifest.read_text())
        data["validation_status"] = "pending"
        manifest.write_text(json.dumps(data))

        problems = check(db, manifest, published)
        assert problems


class TestParentMismatchStopsALostUpdate:
    def test_a_moved_published_parent_is_rejected(self, candidate, tmp_path) -> None:  # noqa: ANN001
        """Another publication landed while this run computed. Promoting anyway
        would silently discard it."""
        db, manifest = candidate
        moved = tmp_path / "published.manifest.json"
        moved.write_text(json.dumps({"snapshot_id": "parent-2"}))

        problems = check(db, manifest, moved)
        assert any("parent mismatch" in p for p in problems)
        assert any("would discard the intervening snapshot" in p for p in problems)

    def test_a_matching_parent_passes(self, candidate, published) -> None:  # noqa: ANN001
        db, manifest = candidate
        assert not any("parent mismatch" in p for p in check(db, manifest, published))


class TestCommitProvenance:
    def test_a_candidate_built_from_another_commit_is_rejected(
        self, candidate, published, monkeypatch  # noqa: ANN001
    ) -> None:
        """Publishing a candidate built from different code than the job checked
        out would attribute one commit's output to another."""
        db, manifest = candidate
        monkeypatch.setenv("EXPECTED_COMMIT", "deadbeefcafe0000")

        problems = check(db, manifest, published)
        assert any("was built from commit" in p for p in problems)

    def test_the_matching_commit_prefix_passes(
        self, candidate, published, monkeypatch  # noqa: ANN001
    ) -> None:
        """The manifest stores 12 characters; the workflow passes the full SHA."""
        db, manifest = candidate
        monkeypatch.setenv("EXPECTED_COMMIT", "9c0da76be9e900fc90b6aad3c5652b44331059f2")

        assert not any("was built from commit" in p for p in check(db, manifest, published))


class TestPlaceholderProvenanceIsRejected:
    def test_an_unattributable_candidate_cannot_be_published(
        self, candidate, published  # noqa: ANN001
    ) -> None:
        db, manifest = candidate
        data = json.loads(manifest.read_text())
        data["code_commit_sha"] = "unknown"
        manifest.write_text(json.dumps(data))

        problems = check(db, manifest, published)
        assert any("code_commit_sha" in p for p in problems)

    def test_the_legacy_exemption_does_not_apply_to_candidates(
        self, candidate, published  # noqa: ANN001
    ) -> None:
        """The exemption covers the existing rollback artefact only. A newly built
        candidate carrying it would be using a documented gap as a loophole."""
        db, manifest = candidate
        data = json.loads(manifest.read_text())
        data["code_commit_sha"] = "unknown"
        data["legacy_provenance_exemption"] = "trying to sneak through"
        manifest.write_text(json.dumps(data))

        problems = check(db, manifest, published)
        assert any("code_commit_sha" in p for p in problems)


class TestMissingFiles:
    def test_a_missing_candidate_is_reported(self, tmp_path, published) -> None:  # noqa: ANN001
        problems = check(tmp_path / "absent.db", tmp_path / "absent.json", published)
        assert any("missing" in p for p in problems)

    def test_a_requested_run_report_must_exist(
        self, candidate, published, tmp_path  # noqa: ANN001
    ) -> None:
        db, manifest = candidate
        missing_report = tmp_path / "missing-run-report.json"

        problems = check(
            db,
            manifest,
            published,
            run_report=missing_report,
        )

        assert any("run report is missing" in problem for problem in problems)


@pytest.mark.parametrize("change", [
    "UPDATE orderbook_snapshots SET source_timestamp='2026-11-30 23:35:00' WHERE id=2",
    "UPDATE markets SET close_time='2026-12-01 01:45:00' WHERE id=2",
])
def test_delayed_publication_needs_a_still_open_market_with_recent_exchange_data(
    full_run, published, monkeypatch, change
):
    db, manifest, report = full_run
    with closing(sqlite3.connect(db)) as con:
        con.execute(change)
        con.commit()
    meta = json.loads(manifest.read_text())
    meta["sha256"] = sha256_of(db)
    manifest.write_text(json.dumps(meta))
    assert check(db, manifest, published, run_report=report) == []
    monkeypatch.setattr("verify_candidate.utcnow", lambda: datetime(
        2026, 12, 1, 2, 15, tzinfo=timezone.utc
    ))
    assert check(db, manifest, published, run_report=report) == [
        "polymarket: no still-open market with a fresh in-run ask at publication"
    ]
