"""Tests for t-distribution confidence intervals in experiment analysis."""

import pytest

from analysis.analyze import _statistics, _student_t_critical


def test_student_t_critical_values_and_single_sample_interval():
    assert _student_t_critical(1) == pytest.approx(12.706205, rel=1e-6)
    assert _student_t_critical(9) == pytest.approx(2.262157, rel=1e-6)

    single = _statistics([4.0])
    assert single == {
        "n": 1,
        "mean": 4.0,
        "std": None,
        "ci95_low": None,
        "ci95_high": None,
    }
