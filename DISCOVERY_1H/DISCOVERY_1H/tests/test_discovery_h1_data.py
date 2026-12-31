from datetime import datetime, timezone

import pandas as pd
import pytest

from discovery_h1_data import fetch_h1


class FakeTicker:
    def __init__(self, frame, calls):
        self.frame = frame
        self.calls = calls

    def history(self, **kwargs):
        self.calls.update(kwargs)
        return self.frame.copy()


def make_frame():
    index = pd.DatetimeIndex([
        "2026-12-30 16:00:00+00:00",
        "2026-12-30 17:00:00+00:00",
    ])

    return pd.DataFrame({
        "Open": [100.0, 101.0],
        "High": [102.0, 103.0],
        "Low": [99.0, 100.0],
        "Close": [101.0, 102.0],
        "Volume": [1000, 1200],
    }, index=index)


def test_h1_requests_729_days_and_one_hour():
    calls = {}
    frame = make_frame()

    def factory(symbol):
        assert symbol == "QTEX"
        return FakeTicker(frame, calls)

    now = datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc)

    result = fetch_h1("QTEX", ticker_factory=factory, now=now)

    assert calls["interval"] == "1h"
    assert calls["auto_adjust"] is False
    assert calls["actions"] is False
    assert calls["raise_errors"] is True

    start = pd.Timestamp(calls["start"])
    end = pd.Timestamp(calls["end"])

    assert (end - start).total_seconds() == 729 * 86400
    assert result.attrs["timeframe"] == "H1"
    assert result.attrs["history_days_requested"] == 729
    assert result.attrs["closed_bars_only"] is True


def test_h1_excludes_incomplete_bar():
    calls = {}
    frame = make_frame()

    result = fetch_h1(
        "QTEX",
        ticker_factory=lambda symbol: FakeTicker(frame, calls),
        now=datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc),
    )

    assert len(result) == 1
    assert result.index[0] == pd.Timestamp("2026-12-30 16:00:00+00:00")


def test_h1_rejects_empty_ticker():
    with pytest.raises(ValueError):
        fetch_h1("")


def test_h1_rejects_empty_yahoo_response():
    calls = {}
    empty = pd.DataFrame()

    with pytest.raises(ValueError):
        fetch_h1(
            "QTEX",
            ticker_factory=lambda symbol: FakeTicker(empty, calls),
            now=datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc),
        )


def test_h1_rejects_invalid_ohlcv():
    calls = {}
    invalid = make_frame()
    invalid["High"] = 1.0

    with pytest.raises(ValueError):
        fetch_h1(
            "QTEX",
            ticker_factory=lambda symbol: FakeTicker(invalid, calls),
            now=datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc),
        )
