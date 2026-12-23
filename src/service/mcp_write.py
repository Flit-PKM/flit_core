"""MCP write tool: propose or apply note changes."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import AuthorizationError, ValidationError
from ids import new_id
from models.proposal import Proposal, ProposalState
from service.diff import apply_patch_to_text, make_unified_diff
from service.events import append_event
from service.note import get_note_or_404
from service.note_markdown import parse_note_body
from service.note_persistence import create_note_row, save_note_body
from flit_mcp.auth.context import McpAuthContext


def _author(ctx: McpAuthContext) -> str:
    cid = ctx.client_id or "unknown"
    return f"agent:{cid}"


def _apply_allowed(
    ctx: McpAuthContext, body: str, extra_tags: list[str] | None = None
) -> bool:
    if not ctx.allows_apply():
        return False
    grants = ctx.apply_grants()
    if not grants:
        return True
    try:
        parsed = parse_note_body(body)
    except Exception:
        return False
    if parsed.notebook and f"apply:notebook={parsed.notebook}" in grants:
        return True
    tag_grants = {g.split("=", 1)[1] for g in grants if g.startswith("apply:tag=")}
    have = set(parsed.tags) | set(extra_tags or [])
    if tag_grants and have & tag_grants:
        return True
    return False


async def mcp_write(
    session: AsyncSession,
    ctx: McpAuthContext,
    *,
    note_id: str | None,
    base_version: int | None,
    patch: str | None,
    content: str | None,
    reason: str,
    mode: str = "propose",
) -> dict:
    if patch and content:
        raise ValidationError("Provide exactly one of patch or content")
    if not patch and not content:
        raise ValidationError("patch or content is required")
    if not reason.strip():
        raise ValidationError("reason is required")

    effective_mode = mode
    downgraded = False
    if effective_mode == "apply" and not ctx.allows_apply():
        effective_mode = "propose"
        downgraded = True

    author = _author(ctx)

    if note_id is None:
        if not content:
            raise ValidationError("content is required to create a note")
        if effective_mode == "apply":
            if not ctx.allows_propose() and not ctx.allows_apply():
                raise AuthorizationError("notes:propose or notes:apply required")
            if not _apply_allowed(ctx, content):
                effective_mode = "propose"
                downgraded = True
        if effective_mode == "apply":
            note = await create_note_row(
                session, user_id=ctx.user_id, body=content, actor=author
            )
            return {
                "note_id": note.id,
                "version": note.version,
                "state": "applied",
                "downgraded_to_propose": downgraded,
            }
        prop_id = new_id()
        prop = Proposal(
            id=prop_id,
            user_id=ctx.user_id,
            note_id=None,
            base_version=None,
            patch=None,
            full_content=content,
            reason=reason.strip(),
            state=ProposalState.PENDING,
            author=author,
        )
        session.add(prop)
        await session.flush()
        await append_event(
            session,
            user_id=ctx.user_id,
            actor=author,
            type="proposal.created",
            proposal_id=prop.id,
            summary={"reason": reason, "new_note": True},
        )
        return {
            "proposal_id": prop.id,
            "note_id": None,
            "state": "pending",
            "downgraded_to_propose": downgraded,
        }

    note = await get_note_or_404(session, note_id, ctx.user_id)
    if effective_mode == "apply":
        from service.note_category import list_categories_for_note

        cats = await list_categories_for_note(session, note.id)
        if not _apply_allowed(ctx, note.body, extra_tags=[c.name for c in cats]):
            effective_mode = "propose"
            downgraded = True

    if effective_mode == "apply":
        new_body = content if content else apply_patch_to_text(note.body, patch or "")
        note = await save_note_body(
            session,
            note,
            body=new_body,
            actor=author,
            base_version=base_version,
        )
        return {
            "note_id": note.id,
            "version": note.version,
            "state": "applied",
            "downgraded_to_propose": downgraded,
        }

    if not ctx.allows_propose():
        raise AuthorizationError("notes:propose scope required")

    bv = base_version if base_version is not None else note.version
    if bv < note.version:
        prop_id = new_id()
        prop = Proposal(
            id=prop_id,
            user_id=ctx.user_id,
            note_id=note.id,
            base_version=bv,
            patch=patch,
            full_content=content,
            reason=reason.strip(),
            state=ProposalState.STALE,
            author=author,
        )
        session.add(prop)
        await session.flush()
        return {
            "proposal_id": prop.id,
            "note_id": note.id,
            "version": note.version,
            "state": "stale",
            "downgraded_to_propose": downgraded,
        }

    stored_patch = patch
    if content and not patch:
        base = note.body
        stored_patch = make_unified_diff(base, content)

    prop_id = new_id()
    prop = Proposal(
        id=prop_id,
        user_id=ctx.user_id,
        note_id=note.id,
        base_version=bv,
        patch=stored_patch,
        full_content=content if not stored_patch else None,
        reason=reason.strip(),
        state=ProposalState.PENDING,
        author=author,
    )
    session.add(prop)
    await session.flush()
    await append_event(
        session,
        user_id=ctx.user_id,
        actor=author,
        type="proposal.created",
        note_id=note.id,
        proposal_id=prop.id,
        summary={"reason": reason},
    )
    return {
        "proposal_id": prop.id,
        "note_id": note.id,
        "state": "pending",
        "downgraded_to_propose": downgraded,
    }