"""The gate runs the property tests with the "gate" Hypothesis profile (lpe-3or.8).

This test is not in test_properties.py, so that the explore command, which
runs only that file with another profile, does not fail it.
"""

from hypothesis import settings


def test_the_gate_profile_generates_the_same_cases_on_each_run():
    current = settings.default
    assert current.derandomize is True
    assert current.max_examples == 200
    assert current.database is None
    assert current.deadline is None
