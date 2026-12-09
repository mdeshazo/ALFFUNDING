"""The ALF Funding config in outreach/config loads and runs the night shift."""
from datetime import datetime
from pathlib import Path

import pytest
import pytz

CONFIG = Path(__file__).resolve().parents[2] / "config" / "sellbird.local.yaml"


@pytest.fixture
def config():
    from sellbird.config import load_config
    return load_config(str(CONFIG))


@pytest.mark.parametrize("clock, quiet", [
    ("06:30", False), ("07:30", True), ("12:00", True), ("19:59", True), ("20:30", False), ("02:00", False),
])
def test_thinks_at_night_quiet_by_day(config, monkeypatch, clock, quiet):
    from sellbird import main

    hour, minute = map(int, clock.split(":"))
    fixed = pytz.timezone("America/Phoenix").localize(datetime(2026, 12, 9, hour, minute))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed

    monkeypatch.setattr(main, "datetime", Clock)
    assert main.in_quiet_hours(config) is quiet


def test_daytime_still_sends_approved_cold_email(config):
    from sellbird import main
    # Quiet hours in the day stop prospecting and writing, not mail that's due
    # inside each recipient's own 9:00 to 4:30 window.
    assert main.sends_through_quiet_hours(config) is True
