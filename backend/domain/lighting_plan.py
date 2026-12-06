"""Compatibility entry point for the lighting-plan allocation core."""
from domain.tour_lighting import (  # noqa: F401
    OFF, PLANNED, LOCKED, SETTLED,
    TourLightingError, Tier, TourSession, PlanningPolicy, BudgetPolicy,
    Assignment, DayPlan, TourLightingDay, LightingDay,
    tier_from_dict, session_from_dict,
    tier_passes_gate, usable_tiers, allocate, allocate_tiers, select_tiers,
    plan_day, build_plan, schedule_day, plan_tours,
    is_popular, is_small,
)
