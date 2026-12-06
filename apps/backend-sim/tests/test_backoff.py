import pytest
from telemetry.backoff import backoff_delay


@pytest.mark.parametrize("attempt,expected", [(0, 1.0), (1, 2.0), (2, 4.0), (4, 16.0), (5, 30.0), (20, 30.0)])
def test_doubles_then_caps_without_jitter(attempt, expected):
    assert backoff_delay(attempt, rand=lambda: 0.5) == pytest.approx(expected)


def test_jitter_bounds():
    assert backoff_delay(3, rand=lambda: 0.0) == pytest.approx(8.0 * 0.8)
    assert backoff_delay(3, rand=lambda: 1.0) == pytest.approx(8.0 * 1.2)


def test_huge_attempt_does_not_overflow():
    assert backoff_delay(5000, rand=lambda: 0.5) == pytest.approx(30.0)
