"""Compatibility alias for the paper-tour lighting domain core."""
from domain.tour_lighting import *  # noqa: F401,F403
from domain.tour_lighting import (  # noqa: F401
    TourLightingDay, TourSchedule, TourSession, Tier, PlanningPolicy,
    Assignment, DayPlan, Settlement, ReplanOutcome,
    allocate, plan_day, schedule_day, usable_tiers, tier_passes_gate,
    session_from_dict, tier_from_dict, report_from_dict,
)
