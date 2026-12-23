from __future__ import annotations

import json

from sqlalchemy import select

from flit_mcp.auth.contextvar import get_current_mcp_auth
from flit_mcp.db import mcp_db_session
from flit_mcp.router_setup import flit_mcp_router
from models.comment import Comment
from models.note import Note
from models.proposal import Proposal, ProposalState
from service.note import get_note_or_404
from service.note_markdown import parse_note_body

_MARKDOWN = "text/markdown"
_JSON = "application/json"


@flit_mcp_router.resource("flit://note/{note_id}", mime_type=_MARKDOWN)
async def resource_note_markdown(note_id: str) -> str:
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        note = await get_note_or_404(db, note_id, ctx.user_id)
        return note.body


@flit_mcp_router.resource("flit://inbox", mime_type=_JSON)
async def resource_inbox() -> str:
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        notes = (
            await db.execute(
                select(Note).where(Note.user_id == ctx.user_id).order_by(Note.updated_at.desc())
            )
        ).scalars().all()
        review_ids = []
        for n in notes:
            try:
                if parse_note_body(n.body).status == "review":
                    review_ids.append(n.id)
            except Exception:
                continue
        open_comments = (
            await db.execute(
                select(Comment).where(
                    Comment.user_id == ctx.user_id,
                    Comment.resolved == False,
                    Comment.author.startswith("agent:"),
                )
            )
        ).scalars().all()
        pending = (
            await db.execute(
                select(Proposal).where(
                    Proposal.user_id == ctx.user_id,
                    Proposal.state == ProposalState.PENDING,
                )
            )
        ).scalars().all()
        return json.dumps(
            {
                "review_note_ids": review_ids,
                "open_agent_comment_note_ids": list({c.note_id for c in open_comments}),
                "pending_proposal_ids": [p.id for p in pending],
            }
        )