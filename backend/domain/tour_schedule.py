"""Compatibility alias for the paper-tour schedule core."""
from domain.tour_lighting import *  # noqa: F401,F403
from domain.tour_lighting import (  # noqa: F401
    TourLightingDay, TourSchedule, TourPlanner, LightingScheduler,
    TourSession, Tier, PlanningPolicy, DayPlan, ReplanOutcome,
    allocate, plan_day, schedule_day, plan_tours,
)
