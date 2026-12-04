from fastapi import APIRouter

from trip_app.agents.routers import router as agents_router
from trip_app.decisions.routers import router as decisions_router
from trip_app.games.routers import router as games_router
from trip_app.health.routers import router as health_router
from trip_app.histories.routers import router as histories_router
from trip_app.meetings.routers import router as meetings_router
from trip_app.photos.routers import router as photos_router
from trip_app.timeline.routers import router as timeline_router
from trip_app.trips.routers import router as trips_router
from trip_app.users.routers import router as users_router

router = APIRouter(prefix="/v1")
for domain_router in (
    health_router,
    users_router,
    meetings_router,
    trips_router,
    games_router,
    decisions_router,
    timeline_router,
    photos_router,
    agents_router,
    histories_router,
):
    router.include_router(domain_router)
