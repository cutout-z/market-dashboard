"""The vol-event countdown counts down to an instant, not to the browser's local reading of New York time."""

from datetime import datetime, timezone

import app.routes.partials as partials
from app.sources.calendar import with_time_flags

EVENT = {"title": "CPI", "country": "USD", "impact": "High", "date": "2026-07-15", "time": "08:30"}


def test_start_utc_is_new_york_converted():
    now = datetime(2026, 7, 14, 12, 0, tzinfo=timezone.utc)
    (e,) = with_time_flags([EVENT], now)
    # 08:30 New York in July is EDT, UTC-4
    assert e["start_utc"] == "2026-07-15T12:30:00Z"


def test_start_utc_respects_winter_offset():
    now = datetime(2026, 1, 14, 12, 0, tzinfo=timezone.utc)
    (e,) = with_time_flags([{**EVENT, "date": "2026-01-15"}], now)
    assert e["start_utc"] == "2026-01-15T13:30:00Z"


def test_partial_sends_the_instant(client, monkeypatch):
    future = {**EVENT, "date": "2099-07-15"}
    monkeypatch.setattr(partials.calendar_source, "get_cached", lambda: {"events": [future]})
    html = client.get("/partials/vol-countdown").text
    assert 'data-event-start="2099-07-15T12:30:00Z"' in html
    assert "data-event-time" not in html
