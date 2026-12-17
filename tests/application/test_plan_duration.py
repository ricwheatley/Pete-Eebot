from __future__ import annotations

import pytest

from pete_e.application.exceptions import ValidationError
from pete_e.application.retired_programming import LEGACY_PLAN_WEEKS, validate_legacy_weeks


def test_legacy_request_default_is_preserved() -> None:
    assert validate_legacy_weeks(LEGACY_PLAN_WEEKS) == 4


@pytest.mark.parametrize("weeks", [1, 3, 4.0, 5, 12, True])
def test_invalid_legacy_request_preserves_the_client_error(weeks: int) -> None:
    with pytest.raises(ValidationError) as exc_info:
        validate_legacy_weeks(weeks)

    assert exc_info.value.code == "unsupported_plan_duration"
    assert exc_info.value.http_status == 400
    assert "programming is retired" in exc_info.value.message
