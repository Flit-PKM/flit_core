"""Proposal queries and diff payloads for REST/MCP."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError
from models.note import Note
from models.proposal import Proposal, ProposalState
from service.diff import apply_patch_to_text, make_unified_diff, parse_hunks
from service.note_persistence import get_version_body


async def get_proposal_for_user(
    session: AsyncSession, proposal_id: str, user_id: int
) -> Proposal:
    p = await session.get(Proposal, proposal_id)
    if not p or p.user_id != user_id:
        raise NotFoundError("Proposal not found")
    return p


async def list_proposals(
    session: AsyncSession,
    *,
    user_id: int,
    state: str | None = None,
    note_id: str | None = None,
    limit: int = 50,
) -> list[Proposal]:
    stmt = select(Proposal).where(Proposal.user_id == user_id)
    if state:
        stmt = stmt.where(Proposal.state == state)
    if note_id:
        stmt = stmt.where(Proposal.note_id == note_id)
    stmt = stmt.order_by(Proposal.created_at.desc()).limit(min(max(limit, 1), 200))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def build_diff_payload(
    session: AsyncSession, proposal: Proposal
) -> dict[str, Any]:
    note: Note | None = None
    current_body = ""
    current_version = 0
    if proposal.note_id:
        note = await session.get(Note, proposal.note_id)
        if note:
            current_body = note.body
            current_version = note.version

    base_version = proposal.base_version or (note.version if note else 0)
    base_body = ""
    if proposal.note_id and base_version:
        base_body = await get_version_body(session, proposal.note_id, base_version) or (
            current_body if note else ""
        )
    elif proposal.full_content and proposal.note_id is None:
        base_body = ""

    proposed_body = proposal.full_content or ""
    if proposal.patch and (base_body or proposal.note_id):
        try:
            proposed_body = apply_patch_to_text(base_body, proposal.patch)
        except Exception:
            proposed_body = ""
    if not proposed_body and proposal.full_content:
        proposed_body = proposal.full_content

    unified = proposal.patch or make_unified_diff(base_body, proposed_body)
    hunks = parse_hunks(unified) if unified else []
    is_stale = bool(
        note and proposal.base_version is not None and proposal.base_version < note.version
    )

    title = note.title if note else "New note"
    if note is None and proposed_body:
        from service.note_markdown import parse_note_body

        title = parse_note_body(proposed_body).title

    return {
        "id": proposal.id,
        "note_id": proposal.note_id,
        "title": title,
        "reason": proposal.reason,
        "state": proposal.state,
        "author": proposal.author,
        "user_note": proposal.user_note,
        "base_version": proposal.base_version,
        "current_version": current_version,
        "is_stale": is_stale,
        "base_body": base_body,
        "current_body": current_body,
        "proposed_body": proposed_body,
        "unified_diff": unified,
        "hunks": [h.__dict__ for h in hunks],
        "created_at": proposal.created_at.isoformat() if proposal.created_at else None,
        "resolved_at": proposal.resolved_at.isoformat() if proposal.resolved_at else None,
    }