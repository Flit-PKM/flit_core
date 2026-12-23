from routes.v2.comments import router as comments_v2_router
from routes.v2.events import router as events_v2_router
from routes.v2.notes import router as notes_v2_router
from routes.v2.proposals import router as proposals_v2_router
from routes.v2.sync import router as sync_v2_router

__all__ = [
    "comments_v2_router",
    "events_v2_router",
    "notes_v2_router",
    "proposals_v2_router",
    "sync_v2_router",
]