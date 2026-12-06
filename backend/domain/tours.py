"""Compatibility entry point for the paper-tour lighting schedule core.

The canonical implementation lives in :mod:`domain.tour_lighting`; this module
re-exports its public API so tests written against the ``tours`` vocabulary
import the same deterministic engine.
"""
from domain.tour_lighting import (  # noqa: F401
    OFF, PLANNED, LOCKED, SETTLED,
    REASON_BASELINE, REASON_POPULAR_UPGRADE, REASON_UPGRADE,
    REASON_FAIR_UPGRADE, REASON_OFF_NO_TIER, REASON_OFF_BUDGET,
    TourLightingError, Tier, TourSession, SessionSpec, Tour,
    PlanningPolicy, SchedulePolicy, BudgetPolicy,
    Assignment, DayPlan, MeasurementReport, Settlement, ReportOutcome, ReplanOutcome,
    TourLightingDay, TourSchedule, LightingDay, ExposureLedger, ExposureDay,
    TourPlanner, LightingScheduler,
    tier_from_dict, session_from_dict, report_from_dict, parse_clock_minutes,
    tier_passes_gate, evaluate_gate, usable_tiers, filter_usable_tiers,
    is_popular, is_small, allocate, allocate_tiers, select_tiers,
    plan_day, build_plan, schedule_day, plan_tours,
    make_tier, make_session, make_report,
)

__all__ = [name for name in list(globals()) if not name.startswith("_") and name not in ("annotations",)]
