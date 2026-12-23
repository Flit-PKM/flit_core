"""Accept/reject proposals and apply patches."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import ConflictError, NotFoundError, ValidationError
from models.note import Note
from models.proposal import Proposal, ProposalState
from service.events import append_event
from service.proposal import build_diff_payload
from service.note_persistence import create_note_row, get_version_body, save_note_body


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def accept_proposal(
    session: AsyncSession,
    proposal: Proposal,
    *,
    user_actor: str = "user",
    edited_body: str | None = None,
) -> tuple[Proposal, Note | None]:
    if proposal.state not in (ProposalState.PENDING, ProposalState.PARTIALLY_ACCEPTED):
        raise ValidationError(f"Proposal is not pending: {proposal.state}")

    note: Note | None = None
    if proposal.note_id is None:
        content = edited_body or proposal.full_content
        if not content:
            raise ValidationError("New note proposal has no content")
        note = await create_note_row(
            session,
            user_id=proposal.user_id,
            body=content,
            actor=proposal.author,
        )
        proposal.note_id = note.id
    else:
        note = await session.get(Note, proposal.note_id)
        if not note or note.user_id != proposal.user_id:
            raise NotFoundError("Note not found")
        if proposal.base_version is not None and proposal.base_version != note.version:
            raise ConflictError(
                f"Proposal is stale: base_version={proposal.base_version}, current={note.version}"
            )
        base_ver = proposal.base_version or note.version
        base_body = await get_version_body(session, note.id, base_ver)
        if base_body is None:
            base_body = note.body
        if edited_body is not None:
            new_body = edited_body
        elif proposal.full_content is not None:
            new_body = proposal.full_content
        elif proposal.patch:
            payload = await build_diff_payload(session, proposal)
            new_body = payload.get("proposed_body") or ""
            if not new_body.strip():
                raise ValidationError("Could not apply proposal patch")
        else:
            raise ValidationError("Proposal has no patch or content")
        note = await save_note_body(
            session,
            note,
            body=new_body,
            actor=user_actor,
            base_version=note.version,
            event_type="note.updated",
        )

    proposal.state = ProposalState.ACCEPTED
    proposal.resolved_at = _utcnow()
    await session.flush()
    await append_event(
        session,
        user_id=proposal.user_id,
        actor=user_actor,
        type="proposal.resolved",
        note_id=proposal.note_id,
        proposal_id=proposal.id,
        summary={"state": proposal.state, "accepted": True},
    )
    return proposal, note


async def reject_proposal(
    session: AsyncSession,
    proposal: Proposal,
    *,
    user_note: str | None = None,
) -> Proposal:
    if proposal.state != ProposalState.PENDING:
        raise ValidationError("Only pending proposals can be rejected")
    proposal.state = ProposalState.REJECTED
    proposal.user_note = user_note
    proposal.resolved_at = _utcnow()
    await session.flush()
    await append_event(
        session,
        user_id=proposal.user_id,
        actor="user",
        type="proposal.resolved",
        note_id=proposal.note_id,
        proposal_id=proposal.id,
        summary={"state": proposal.state, "accepted": False},
    )
    return proposal