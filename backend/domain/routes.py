"""Mount fixture scopes, current batches and independent signoff."""
from fastapi import APIRouter
from domain import fit_routes,fixture_routes,replacement_routes,shade_routes,tour_routes
router=APIRouter()
for section in (fixture_routes,shade_routes,fit_routes,replacement_routes,tour_routes):
    router.include_router(section.router)
