"""Compatibility alias for the tour-session domain core."""
from domain.tour_lighting import *  # noqa: F401,F403
from domain.tour_lighting import (  # noqa: F401
    TourLightingDay, TourSession, Tier, PlanningPolicy,
    allocate, plan_day, session_from_dict, tier_from_dict, report_from_dict,
    usable_tiers, tier_passes_gate, is_popular, is_small,
)
