"""Shared robust summaries. Callers validate units, input identity and evidence."""
from statistics import median


def center_spread(values):
    xs = list(values)
    mid = median(xs)
    return mid, median(abs(x - mid) for x in xs)


def time_margin(before, before_mad, after_mad, floor_pct=5):
    """Practical noise band, not a statistical significance test."""
    return max(before * (floor_pct / 100), 2 * before_mad, 2 * after_mad)
