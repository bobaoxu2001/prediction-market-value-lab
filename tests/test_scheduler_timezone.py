from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from apscheduler.triggers import cron

from pmvl_shared.config import get_settings
from pmvl_worker.scheduler import build_scheduler


def test_daily_jobs_fire_in_utc_on_a_non_utc_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cron, "get_localzone", lambda: ZoneInfo("Asia/Shanghai"))
    settings = get_settings()
    monkeypatch.setattr(settings, "daily_snapshot_hour_utc", 23)
    monkeypatch.setattr(settings, "daily_snapshot_minute_utc", 15)

    scheduler = build_scheduler()
    now = datetime(2026, 12, 1, 22, tzinfo=UTC)
    expected = {
        "snapshot": datetime(2026, 12, 1, 23, 15, tzinfo=UTC),
        "collection_health": datetime(2026, 12, 1, 23, 50, tzinfo=UTC),
        "backtest": datetime(2026, 12, 2, 0, 15, tzinfo=UTC),
        "calibrate": datetime(2026, 12, 2, 1, 15, tzinfo=UTC),
        "prune": datetime(2026, 12, 2, 4, 30, tzinfo=UTC),
        "map_stations": datetime(2026, 12, 2, 5, tzinfo=UTC),
    }
    for job_id, expected_time in expected.items():
        trigger = scheduler.get_job(job_id).trigger
        assert trigger.get_next_fire_time(None, now) == expected_time, job_id
