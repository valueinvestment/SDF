import pytest
from scripts.measure.stats import percentile, summarize


def test_nearest_rank_percentile_returns_observed_samples():
    values = [5.0, 1.0, 3.0, 2.0, 4.0]
    assert percentile(values, 50) == 3.0
    assert percentile(values, 95) == 5.0
    assert percentile(values, 0) == 1.0


def test_percentile_of_nothing_is_an_error():
    with pytest.raises(ValueError):
        percentile([], 50)


def test_summarize():
    assert summarize([1.0, 2.0, 3.0, 4.0]) == {"n": 4, "min": 1.0, "p50": 2.0, "p95": 4.0, "max": 4.0}
