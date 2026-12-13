from types import SimpleNamespace
import pytest

from pete_e.domain import rest_policy
from pete_e.domain.weekly_plan_presentation import (
    normalize_weekly_plan_row,
    render_session_text,
)
from pete_e.application.services import WgerExportService
from tests.wger_export_support import CATALOG_UUID

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("bad", [-1, 1801, True, 1.0, 1.5, "60", None])
def test_seconds_are_strict(bad):
    with pytest.raises(ValueError):
        rest_policy.validate({"warmup": bad}, {})
    with pytest.raises(ValueError):
        rest_policy.validate({}, {CATALOG_UUID: {"core": bad}})


def test_precedence_and_warmup_separation():
    groups = {"main": 200, "core": 0}
    overrides = {CATALOG_UUID: {"main": 1800}}
    rest_policy.validate(groups, overrides)

    def get(group, identity=CATALOG_UUID):
        return rest_policy.resolve(group, 2, identity, groups, overrides)

    assert get("main") == (1800, "exercise")
    assert get("main", None) == (200, "profile")
    assert get("core") == (0, "profile")
    assert get("assistance") == (90, "default")
    assert get("warmup") == (60, "default")
    assert get("mobility") == get("conditioning") == (None, "default")
    for invalid in [{"unknown": {}}, {CATALOG_UUID: {}}, {CATALOG_UUID: {"assist": 2}}]:
        with pytest.raises(ValueError):
            rest_policy.validate({}, invalid)


def test_zero_rest_keeps_weight_and_rir():
    row = dict(
        day_of_week=1,
        exercise_name="Lift",
        sets=2,
        reps=5,
        target_weight_kg=35,
        rir=2,
        details=dict(rest_policy=dict(group="assistance", seconds=0)),
    )
    text = render_session_text(
        normalize_weekly_plan_row(
            row,
            source_position=1,
            workout_display_order=lambda **kw: 1,
            stretch_session_type="stretch_routine",
        )
    )
    assert all(x in text for x in ["35 kg", "RIR 2", "Rest 0 s"])


def test_mobility_expansion_and_conditioning_backoff():
    calls = []
    service = WgerExportService(
        SimpleNamespace(),
        SimpleNamespace(set_config=lambda *args: calls.append(args)),
        validation_service=SimpleNamespace(),
    )
    mobility = dict(
        session_type="stretch_routine",
        steps=[dict(name="A"), dict(name="B")],
        rest_policy=dict(group="mobility", seconds=15),
    )
    run = dict(session_type="tempo", rest_policy=dict(group="conditioning", seconds=25))
    entries = [dict(exercise=1, details=mobility), dict(exercise=530, details=run)]
    payload = dict(days=[dict(day_of_week=1, exercises=entries)])
    service._annotate_week_payload(payload, 1)
    service._apply_slot_entry_configs(
        exercise_payload=entries[0], exercise_id=1, slot_entry_id=42
    )
    assert calls == [("rest", 42, 1, 15)]
    assert [e["rest_seconds"] for e in service._expand_stretch_entry(entries[0])] == [
        15,
        15,
    ]
    service._apply_running_backoff_to_payload(
        payload, SimpleNamespace(needs_backoff=True, severity="severe")
    )
    assert entries[1]["details"]["session_type"] == "easy"
    assert (
        entries[1]["rest_seconds"]
        == entries[1]["details"]["rest_policy"]["seconds"]
        == 25
    )


def test_flattened_export_keeps_zero_rest():
    from pete_e.application.wger_sender import _flatten_week_payload

    payload = dict(days=[dict(exercises=[dict(rest_seconds=0)])])
    assert _flatten_week_payload(payload)["sets"][0]["rest_seconds"] == 0
