from routes.v2.categories import router as categories_v2_router
from routes.v2.comments import router as comments_v2_router
from routes.v2.events import router as events_v2_router
from routes.v2.note_categories import router as note_categories_v2_router
from routes.v2.notes import router as notes_v2_router
from routes.v2.proposals import router as proposals_v2_router
from routes.v2.relationships import router as relationships_v2_router
from routes.v2.sync import router as sync_v2_router
from routes.v2.vault import router as vault_v2_router

__all__ = [
    "categories_v2_router",
    "comments_v2_router",
    "events_v2_router",
    "note_categories_v2_router",
    "notes_v2_router",
    "proposals_v2_router",
    "relationships_v2_router",
    "sync_v2_router",
    "vault_v2_router",
]