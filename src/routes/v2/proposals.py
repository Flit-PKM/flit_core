from __future__ import annotations

from typing import Any, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from models.user import User
from schemas.v2.proposal import ProposalAcceptEditedV2, ProposalRejectV2
from service.proposal import build_diff_payload, get_proposal_for_user, list_proposals
from service.proposal_resolve import accept_proposal, reject_proposal

router = APIRouter(prefix="/v2/proposals", tags=["proposals-v2"])


@router.get("")
async def list_proposals_v2(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    state: str | None = Query(None),
    note_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    props = await list_proposals(
        db,
        user_id=current_user.id,
        state=state,
        note_id=note_id,
        limit=limit,
    )
    return {
        "proposals": [
            {
                "id": p.id,
                "note_id": p.note_id,
                "reason": p.reason,
                "state": p.state,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in props
        ]
    }


@router.get("/{proposal_id}")
async def get_proposal_v2(
    proposal_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    p = await get_proposal_for_user(db, proposal_id, current_user.id)
    return await build_diff_payload(db, p)


@router.post("/{proposal_id}/accept")
async def accept_proposal_v2(
    proposal_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    p = await get_proposal_for_user(db, proposal_id, current_user.id)
    p, note = await accept_proposal(db, p, user_actor="user")
    return {
        "proposal_id": p.id,
        "state": p.state,
        "note_id": p.note_id,
        "version": note.version if note else None,
    }


@router.post("/{proposal_id}/reject")
async def reject_proposal_v2(
    proposal_id: str,
    payload: ProposalRejectV2,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    p = await get_proposal_for_user(db, proposal_id, current_user.id)
    p = await reject_proposal(db, p, user_note=payload.user_note)
    return {"proposal_id": p.id, "state": p.state}


@router.post("/{proposal_id}/accept-edited")
async def accept_edited_proposal_v2(
    proposal_id: str,
    payload: ProposalAcceptEditedV2,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    p = await get_proposal_for_user(db, proposal_id, current_user.id)
    p, note = await accept_proposal(
        db, p, user_actor="user", edited_body=payload.body
    )
    return {
        "proposal_id": p.id,
        "state": p.state,
        "note_id": p.note_id,
        "version": note.version if note else None,
    }