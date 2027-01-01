"""Hard-delete a user and dependent rows (explicit order for SQLite/Postgres)."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.access_code import AccessCodeGrant
from models.category import Category
from models.connected_app import ConnectedApp
from models.connection_code import ConnectionCode
from models.feedback_response import FeedbackResponse
from models.mcp_access_token import McpAccessToken
from models.mcp_api_key import McpApiKey
from models.mcp_oauth_authorization_code import (
    McpOAuthAuthorizationCode,
    McpOAuthPendingAuthorization,
)
from models.mcp_oauth_registered_client import McpOAuthRegisteredClient
from models.mcp_refresh_token import McpRefreshToken
from models.note import Note
from models.note_category import NoteCategory
from models.note_line_edit import NoteLineEdit
from models.notesearch import NoteSearch
from models.oauth_access_token import OAuthAccessToken
from models.oauth_refresh_token import OAuthRefreshToken
from models.plan_subscription import PlanSubscription
from models.relationship import Relationship
from models.superuser import Superuser
from models.user import User
from models.vault import (
    FileRevision,
    NoteLink,
    NoteRelationship,
    NoteTag,
    SyncEvent,
    Vault,
    VaultFile,
)


async def hard_delete_user(db: AsyncSession, user_id: int) -> None:
    """Remove user and owned data. Caller must enforce business rules (prune/superuser checks)."""
    await db.execute(delete(McpRefreshToken).where(McpRefreshToken.user_id == user_id))
    await db.execute(delete(McpAccessToken).where(McpAccessToken.user_id == user_id))
    await db.execute(delete(McpApiKey).where(McpApiKey.user_id == user_id))
    await db.execute(
        delete(McpOAuthAuthorizationCode).where(
            McpOAuthAuthorizationCode.user_id == user_id
        )
    )
    await db.execute(
        delete(McpOAuthPendingAuthorization).where(
            McpOAuthPendingAuthorization.user_id == user_id
        )
    )
    await db.execute(
        delete(McpOAuthRegisteredClient).where(
            McpOAuthRegisteredClient.owner_user_id == user_id
        )
    )
    await db.execute(
        delete(OAuthRefreshToken).where(OAuthRefreshToken.user_id == user_id)
    )
    await db.execute(
        delete(OAuthAccessToken).where(OAuthAccessToken.user_id == user_id)
    )
    await db.execute(delete(ConnectionCode).where(ConnectionCode.user_id == user_id))

    note_ids_result = await db.execute(select(Note.id).where(Note.user_id == user_id))
    note_ids = [row[0] for row in note_ids_result.all()]
    if note_ids:
        await db.execute(
            delete(Relationship).where(
                (Relationship.note_a_id.in_(note_ids))
                | (Relationship.note_b_id.in_(note_ids))
            )
        )
        await db.execute(delete(NoteCategory).where(NoteCategory.note_id.in_(note_ids)))
        await db.execute(delete(NoteLineEdit).where(NoteLineEdit.note_id.in_(note_ids)))
        await db.execute(delete(NoteSearch).where(NoteSearch.note_id.in_(note_ids)))
    await db.execute(delete(Note).where(Note.user_id == user_id))
    await db.execute(delete(Category).where(Category.user_id == user_id))
    vault_ids_result = await db.execute(select(Vault.id).where(Vault.user_id == user_id))
    vault_ids = [row[0] for row in vault_ids_result.all()]
    if vault_ids:
        file_ids_result = await db.execute(
            select(VaultFile.id).where(VaultFile.vault_id.in_(vault_ids))
        )
        file_ids = [row[0] for row in file_ids_result.all()]
        await db.execute(delete(NoteTag).where(NoteTag.vault_id.in_(vault_ids)))
        await db.execute(
            delete(NoteRelationship).where(NoteRelationship.vault_id.in_(vault_ids))
        )
        await db.execute(delete(NoteLink).where(NoteLink.vault_id.in_(vault_ids)))
        await db.execute(delete(SyncEvent).where(SyncEvent.vault_id.in_(vault_ids)))
        if file_ids:
            await db.execute(delete(FileRevision).where(FileRevision.file_id.in_(file_ids)))
        await db.execute(delete(VaultFile).where(VaultFile.vault_id.in_(vault_ids)))
        await db.execute(delete(Vault).where(Vault.id.in_(vault_ids)))
    await db.execute(delete(ConnectedApp).where(ConnectedApp.user_id == user_id))
    await db.execute(delete(PlanSubscription).where(PlanSubscription.user_id == user_id))
    await db.execute(delete(AccessCodeGrant).where(AccessCodeGrant.user_id == user_id))
    await db.execute(delete(FeedbackResponse).where(FeedbackResponse.author_user_id == user_id))
    await db.execute(delete(Superuser).where(Superuser.user_id == user_id))
    await db.execute(delete(User).where(User.id == user_id))
    await db.flush()
