"""Compatibility alias for the lighting-allocation core."""
from domain.tour_lighting import *  # noqa: F401,F403
from domain.tour_lighting import (  # noqa: F401
    TourLightingDay, LightingDay, Tier, PlanningPolicy,
    allocate, allocate_tiers, select_tiers, usable_tiers, tier_passes_gate,
    plan_day, schedule_day,
)
