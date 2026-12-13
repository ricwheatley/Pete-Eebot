from __future__ import annotations

from datetime import date, datetime

import pytest

from pete_e.application.exceptions import BadRequestError, DataAccessError, NotFoundError
from pete_e.application.nutrition_service import (
    NutritionService,
    build_nutrition_context,
    build_nutrition_context_for_profile,
)


class NutritionDal:
    def __init__(self):
        self.inserted = []
        self.profile_inserts = []
        self.profile_updates = []
        self.profile_summary_reads = []
        self.refresh_calls = []

    def insert_nutrition_log(self, record):
        self.inserted.append(record)
        row = {
            "id": 10,
            **record,
        }
        return row, False

    def insert_nutrition_log_for_profile(self, profile_id, record):
        self.profile_inserts.append((profile_id, record))
        row = {"id": 11, "profile_id": profile_id, **record}
        return row, False


    def update_nutrition_log(self, log_id, patch):
        if log_id == 404:
            raise KeyError(log_id)
        row = {
            "id": log_id,
            "eaten_at": datetime(2026,5,5,12,30),
            "local_date": date(2026,5,5),
            "protein_g": 10,
            "carbs_g": 20,
            "fat_g": 5,
            "alcohol_g": 0,
            "fiber_g": 1,
            "estimated_total_calories": None,
            "calories_est": 165,
            "source": "photo_estimate",
            "context": None,
            "confidence": "medium",
            "meal_label": None,
            "notes": None,
            "client_event_id": None,
            "previous_local_date": date(2026,5,5),
        }
        row.update(patch)
        if row.get("estimated_total_calories") is not None:
            row["calories_est"] = row["estimated_total_calories"]
        elif any(k in patch for k in ("protein_g","carbs_g","fat_g","alcohol_g")):
            row["calories_est"] = (row["protein_g"]*4)+(row["carbs_g"]*4)+(row["fat_g"]*9)+(row["alcohol_g"]*7)
        return row

    def update_nutrition_log_for_profile(self, profile_id, log_id, patch):
        self.profile_updates.append((profile_id, log_id, patch))
        if log_id == 404:
            raise KeyError(log_id)
        row = self.update_nutrition_log(log_id, patch)
        row["profile_id"] = profile_id
        return row

    def refresh_daily_summary_range(self, *dates):
        self.refresh_calls.append(dates)

    def get_nutrition_daily_summary(self, target_date):
        return {
            "local_date": target_date,
            "protein_g": 100,
            "carbs_g": 150,
            "fat_g": 60,
            "alcohol_g": 20,
            "fiber_g": 25,
            "calories_est": 1540,
            "meals_logged": 3,
            "source_breakdown": {"photo_estimate": 3},
            "confidence_breakdown": {"medium": 2, "low": 1},
            "last_logged_at": datetime(2026, 5, 5, 19, 30),
        }

    def get_nutrition_daily_summary_for_profile(self, profile_id, target_date):
        self.profile_summary_reads.append((profile_id, target_date))
        return self.get_nutrition_daily_summary(target_date)

    def get_nutrition_daily_summaries(self, start_date, end_date):
        return [
            {
                "date": start_date,
                "protein_g": 80,
                "carbs_g": 120,
                "fat_g": 50,
                "alcohol_g": None,
                "fiber_g": None,
                "calories_est": 1250,
                "meals_logged": 2,
            },
            {
                "date": end_date,
                "protein_g": 100,
                "carbs_g": 150,
                "fat_g": 60,
                "alcohol_g": 20,
                "fiber_g": 25,
                "calories_est": 1540,
                "meals_logged": 3,
            },
        ]

    def get_nutrition_daily_summaries_for_profile(
        self,
        profile_id,
        start_date,
        end_date,
    ):
        self.profile_summary_reads.append((profile_id, start_date, end_date))
        return self.get_nutrition_daily_summaries(start_date, end_date)


def test_log_macros_persists_and_shapes_response():
    service = NutritionService(NutritionDal(), timezone_name="Europe/London")

    payload = service.log_macros(
        {
            "protein_g": 40,
            "carbs_g": 65,
            "fat_g": 18,
            "timestamp": "2026-05-05T12:30:00",
            "client_event_id": "evt-1",
        }
    )

    assert payload["id"] == 10
    assert payload["calories_est"] == 582.0
    assert payload["duplicate"] is False
    assert payload["client_event_id"] == "evt-1"


def test_log_macros_raises_bad_request_for_invalid_payload():
    service = NutritionService(NutritionDal(), timezone_name="Europe/London")

    with pytest.raises(BadRequestError):
        service.log_macros({"protein_g": 0, "carbs_g": 0, "fat_g": 0})


def test_profile_log_uses_resolved_owner_and_does_not_expose_profile_id():
    dal = NutritionDal()
    payload = NutritionService(dal, timezone_name="UTC").log_macros_for_profile(
        27,
        {
            "protein_g": 40,
            "carbs_g": 65,
            "fat_g": 18,
            "source": "profile-test",
        },
        timezone_name="Europe/London",
        now=datetime(2026, 5, 5, 12, 30),
    )

    assert dal.profile_inserts[0][0] == 27
    assert dal.profile_inserts[0][1]["source"] == "profile-test"
    assert "profile_id" not in payload


def test_profile_log_rejects_request_body_owner_and_missing_profile_dal():
    service = NutritionService(NutritionDal(), timezone_name="Europe/London")
    with pytest.raises(BadRequestError, match="profile_id is not accepted"):
        service.log_macros_for_profile(
            27,
            {"protein_g": 40, "carbs_g": 65, "fat_g": 18, "profile_id": 99},
        )

    with pytest.raises(DataAccessError, match="Profile-aware"):
        NutritionService(object()).log_macros_for_profile(
            27,
            {"protein_g": 40, "carbs_g": 65, "fat_g": 18},
        )


def test_daily_summary_shapes_aggregate_payload():
    payload = NutritionService(NutritionDal(), timezone_name="Europe/London").daily_summary("2026-05-05")

    assert payload["date"] == "2026-05-05"
    assert payload["total_protein_g"] == 100
    assert payload["meals_logged"] == 3
    assert payload["total_alcohol_g"] == 20
    assert payload["total_fiber_g"] == 25
    assert payload["data_quality"]["nutrition_data_quality"] == "partial"


def test_profile_daily_summary_uses_profile_aware_loader():
    dal = NutritionDal()
    payload = NutritionService(dal).daily_summary_for_profile(27, "2026-05-05")

    assert payload["meals_logged"] == 3
    assert dal.profile_summary_reads == [(27, date(2026, 5, 5))]


def test_build_nutrition_context_returns_trend_metadata():
    payload = build_nutrition_context(NutritionDal(), target_date=date(2026, 5, 5))

    assert payload["data_quality"]["nutrition_data_quality"] == "partial"
    assert payload["last_7d"]["logging_days"] == 1
    assert payload["last_7d"]["avg_alcohol_g"] == 20.0
    assert payload["last_7d"]["avg_fiber_g"] == 25.0
    assert payload["last_7d"]["avg_estimated_calories"] == 1540.0


def test_build_profile_nutrition_context_requires_and_uses_profile_loader():
    dal = NutritionDal()
    payload = build_nutrition_context_for_profile(
        dal,
        target_date=date(2026, 5, 5),
        profile_id=27,
    )

    assert payload["last_7d"]["meals_logged"] == 3
    assert dal.profile_summary_reads == [
        (27, date(2026, 4, 22), date(2026, 5, 5))
    ]
    with pytest.raises(DataAccessError, match="Profile-aware"):
        build_nutrition_context_for_profile(
            object(),
            target_date=date(2026, 5, 5),
            profile_id=27,
        )


def test_update_log_partial_preserves_untouched_and_refreshes_aggregates():
    dal = NutritionDal()
    payload = NutritionService(dal, timezone_name="Europe/London").update_log(6, {"alcohol_g": 18, "estimated_total_calories": 150})
    assert payload["alcohol_g"] == 18
    assert payload["estimated_total_calories"] == 150
    assert payload["protein_g"] == 10
    assert payload["calories_est"] == 150
    assert dal.refresh_calls


def test_update_log_recomputes_calories_when_estimate_missing():
    payload = NutritionService(NutritionDal(), timezone_name="Europe/London").update_log(6, {"alcohol_g": 10})
    assert payload["calories_est"] == 235


def test_update_log_rejects_invalid_numeric_values():
    service = NutritionService(NutritionDal(), timezone_name="Europe/London")
    with pytest.raises(BadRequestError):
        service.update_log(6, {"alcohol_g": -1})


def test_update_log_invalid_id_and_not_found():
    service = NutritionService(NutritionDal(), timezone_name="Europe/London")
    with pytest.raises(BadRequestError):
        service.update_log(0, {"alcohol_g": 1})
    with pytest.raises(NotFoundError):
        service.update_log(404, {"alcohol_g": 1})


def test_profile_update_uses_owned_operation_and_hides_missing_or_wrong_owner():
    dal = NutritionDal()
    service = NutritionService(dal, timezone_name="Europe/London")

    payload = service.update_log_for_profile(27, 6, {})

    assert payload["id"] == 6
    assert "profile_id" not in payload
    assert dal.profile_updates == [(27, 6, {})]
    with pytest.raises(NotFoundError) as exc:
        service.update_log_for_profile(27, 404, {})
    assert exc.value.code == "nutrition_log_not_found"


def test_profile_operations_fail_closed_without_profile_aware_persistence():
    service = NutritionService(object())

    with pytest.raises(DataAccessError, match="Profile-aware"):
        service.daily_summary_for_profile(27, "2026-05-05")
    with pytest.raises(DataAccessError, match="Profile-aware"):
        service.daily_logs_for_profile(27, "2026-05-05")
    with pytest.raises(DataAccessError, match="Profile-aware"):
        service.update_log_for_profile(27, 6, {})
