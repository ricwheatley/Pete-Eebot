"""Readiness/payload unit seam, explicitly excluding durable export authority.

These older prescription fixtures replace the coordinator with a recording port.
13b ownership, staging and failure assertions use the real state machine and PG
in test_wger_exports_integration.py, not this harness.
"""

from contextlib import contextmanager

from pete_e.application.services import WgerExportService


class PayloadExportHarness(WgerExportService):
    @contextmanager
    def _owned_export(self, plan_id):
        self.export_state = RecordingPayloadSubmission(self)
        yield self


class RecordingPayloadSubmission:
    def __init__(self, service):
        self.service = service

    def check_loads(self, payload):
        pass

    def daily_load(self, entry, calculated):
        from pete_e.domain.equipment import prescribe

        return prescribe(
            dict(kind="machine", minimum=0.5, maximum=500, increment=0.5), calculated
        )

    def pending(self, *args):
        return None

    def exported(self, plan_id, week_number, start):
        checker = getattr(self.service.dal, "was_week_exported", None)
        return bool(checker and checker(plan_id, week_number))

    def submit(self, *, plan_id, week_number, start, payload, request_key=None):
        service = self.service
        service._resolve_export_ids(payload)
        # A fixed synthetic handle is sufficient for payload-only contracts.
        trace = (
            service._write_payload_days(
                payload=payload, start_date=start, routine_id=42
            )
            if all(
                hasattr(service.client, name)
                for name in (
                    "create_day",
                    "create_slot",
                    "create_slot_entry",
                    "set_config",
                )
            )
            else []
        )
        service.dal.record_wger_export(
            plan_id,
            week_number,
            payload,
            response={"routine_id": 42, "days": trace},
            routine_id=42,
        )
        return {
            "status": "exported",
            "routine_id": 42,
            "deleted_existing": False,
            "days": len(trace),
        }
