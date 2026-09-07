"""Catalog performance rules, independent of provider IDs and performed evidence.

The legacy Exercise/plan rows remain repetition prescriptions. These canonical
values are the W02 foundation; adopting them in plans and Wger is W04.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class PerformanceKind(StrEnum):
    UNKNOWN = "unknown"
    WEIGHTED_REPETITIONS = "weighted_repetitions"
    BODYWEIGHT_REPETITIONS = "bodyweight_repetitions"
    DURATION_HOLD = "duration_hold"
    WEIGHTED_HOLD = "weighted_hold"
    TIME_ACTIVITY = "time_activity"


class PerformanceUnit(StrEnum):
    UNKNOWN = "unknown"
    REPETITIONS = "repetitions"
    SECONDS = "seconds"


class LoadUnit(StrEnum):
    UNKNOWN = "unknown"
    KG = "kg"
    NONE = "none"


class Laterality(StrEnum):
    UNKNOWN = "unknown"
    BILATERAL = "bilateral"
    UNILATERAL = "unilateral"
    ALTERNATING = "alternating"


class RepetitionInterpretation(StrEnum):
    UNKNOWN = "unknown"
    TOTAL = "total"
    PER_SIDE = "per_side"
    NOT_APPLICABLE = "not_applicable"


REPETITION_KINDS = frozenset(
    (PerformanceKind.WEIGHTED_REPETITIONS, PerformanceKind.BODYWEIGHT_REPETITIONS)
)
TIMED_KINDS = frozenset(
    (
        PerformanceKind.DURATION_HOLD,
        PerformanceKind.WEIGHTED_HOLD,
        PerformanceKind.TIME_ACTIVITY,
    )
)


@dataclass(frozen=True)
class ExercisePerformance:
    """Reviewed rules for one catalog UUID, never proof of a performed side.

    No rule is inferred from names, equipment, programming roles or numeric IDs.
    Unknown is explicit. ``metadata_source`` describes rule provenance, not an
    athlete/source owner. Rules survive local catalog ID replacement or removal.
    """

    exercise_uuid: UUID
    kind: PerformanceKind = PerformanceKind.UNKNOWN
    performance_unit: PerformanceUnit = PerformanceUnit.UNKNOWN
    load_unit: LoadUnit = LoadUnit.UNKNOWN
    laterality: Laterality = Laterality.UNKNOWN
    repetition_interpretation: RepetitionInterpretation = (
        RepetitionInterpretation.UNKNOWN
    )
    metadata_source: str = "unknown"

    def __post_init__(self) -> None:
        # Coerce persisted strings, rejecting unrecognized vocabulary immediately.
        object.__setattr__(self, "exercise_uuid", UUID(str(self.exercise_uuid)))
        for name, enum in (
            ("kind", PerformanceKind),
            ("performance_unit", PerformanceUnit),
            ("load_unit", LoadUnit),
            ("laterality", Laterality),
            ("repetition_interpretation", RepetitionInterpretation),
        ):
            object.__setattr__(self, name, enum(getattr(self, name)))
        if (
            not isinstance(self.metadata_source, str)
            or not self.metadata_source.strip()
        ):
            raise ValueError("metadata_source must describe rule provenance")
        rep = self.repetition_interpretation
        if self.kind == PerformanceKind.UNKNOWN:
            if (self.performance_unit, self.load_unit, self.laterality, rep) != (
                PerformanceUnit.UNKNOWN,
                LoadUnit.UNKNOWN,
                Laterality.UNKNOWN,
                RepetitionInterpretation.UNKNOWN,
            ):
                raise ValueError(
                    "unknown performance kind cannot assert units or sides"
                )
        elif self.kind in REPETITION_KINDS:
            if (
                self.performance_unit != PerformanceUnit.REPETITIONS
                or self.load_unit != LoadUnit.KG
            ):
                raise ValueError(
                    "repetition performance uses repetitions and external kg"
                )
            allowed = {
                Laterality.UNKNOWN: {RepetitionInterpretation.UNKNOWN},
                Laterality.BILATERAL: {RepetitionInterpretation.TOTAL},
                Laterality.UNILATERAL: {
                    RepetitionInterpretation.TOTAL,
                    RepetitionInterpretation.PER_SIDE,
                },
                Laterality.ALTERNATING: {
                    RepetitionInterpretation.TOTAL,
                    RepetitionInterpretation.PER_SIDE,
                },
            }
            if rep not in allowed[self.laterality]:
                raise ValueError("repetition interpretation conflicts with laterality")
        else:
            expected_load = (
                LoadUnit.KG
                if self.kind == PerformanceKind.WEIGHTED_HOLD
                else LoadUnit.NONE
            )
            if (self.performance_unit, self.load_unit, rep) != (
                PerformanceUnit.SECONDS,
                expected_load,
                RepetitionInterpretation.NOT_APPLICABLE,
            ):
                raise ValueError(
                    "timed performance uses seconds, matching load and no repetitions"
                )


@dataclass(frozen=True)
class PerformancePrescription:
    """Canonical target values, not an imported outcome or a legacy plan row.

    Repetitions are entered per set with the catalog's interpretation, without any
    automatic doubling/division. For unilateral holds, seconds describe one side's
    hold; the intended/performed sides need explicit mapping in W04.
    """

    exercise_uuid: UUID
    sets: int
    repetitions: int | None = None
    duration_seconds: float | None = None
    external_load_kg: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "exercise_uuid", UUID(str(self.exercise_uuid)))
