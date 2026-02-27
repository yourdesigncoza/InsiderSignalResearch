import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date, timedelta
from src.services.price_fetcher import compute_fetch_ranges


def test_compute_fetch_ranges_no_cache():
    """When no cached prices, returns full range."""
    # Use weekday boundaries: 2021-01-04 (Mon) to 2021-04-02 (Fri)
    ranges = compute_fetch_ranges(
        start=date(2021, 1, 4),
        end=date(2021, 4, 2),
        cached_dates=set(),
    )
    assert len(ranges) == 1
    assert ranges[0] == (date(2021, 1, 4), date(2021, 4, 2))


def test_compute_fetch_ranges_full_cache():
    """When all weekdays cached, returns empty."""
    start = date(2021, 1, 4)
    end = date(2021, 4, 4)
    cached = set()
    d = start
    while d <= end:
        if d.weekday() < 5:
            cached.add(d)
        d += timedelta(days=1)
    ranges = compute_fetch_ranges(start, end, cached)
    assert ranges == []


def test_compute_fetch_ranges_partial_gap():
    """Missing Feb produces a fetch range covering Feb."""
    start = date(2021, 1, 4)
    end = date(2021, 3, 31)
    cached = set()
    d = start
    while d <= end:
        if d.weekday() < 5 and d.month != 2:
            cached.add(d)
        d += timedelta(days=1)
    ranges = compute_fetch_ranges(start, end, cached)
    assert len(ranges) >= 1
    assert any(r[0].month <= 2 and r[1].month >= 2 for r in ranges)
