from __future__ import annotations


import pytest

from pete_e.domain.planner_flags import PlannerFeatureFlags, parse_planner_feature_flags


def test_planner_feature_flags_default_to_safe_values() -> None:
    flags = parse_planner_feature_flags("")

    assert flags == PlannerFeatureFlags()
    assert flags.to_dict() == {"experimental_relaxed_session_spacing": False}
    assert flags.non_default_flags() == {}


def test_planner_feature_flags_parse_explicit_overrides() -> None:
    flags = parse_planner_feature_flags("experimental_relaxed_session_spacing=true")

    assert flags.experimental_relaxed_session_spacing is True
    assert flags.non_default_flags() == {"experimental_relaxed_session_spacing": True}


def test_planner_feature_flags_reject_unknown_names() -> None:
    with pytest.raises(ValueError, match="Unknown planner feature flag"):
        parse_planner_feature_flags("unknown_planner_experiment=true")
