"""MCP v2 tools — six verbs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select

from flit_mcp.auth.contextvar import get_current_mcp_auth
from flit_mcp.auth.dependencies import require_mcp_propose, require_mcp_read
from flit_mcp.db import mcp_db_session
from flit_mcp.router_setup import flit_mcp_router
from models.comment import Comment
from models.note import Note
from models.proposal import Proposal, ProposalState
from service.comment import create_comment, get_comment_for_user, update_comment
from service.events import list_events
from service.mcp_write import mcp_write
from service.note import get_note_or_404, get_notes_by_user
from service.note_markdown import parse_note_body
from service.proposal import list_proposals
from service.relationship import list_relationships_for_note


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)


def _snippet(body: str, limit: int = 240) -> str:
    parsed = parse_note_body(body)
    text = f"{parsed.title}\n{parsed.markdown_body}".strip()
    return text[:limit] + ("…" if len(text) > limit else "")


@flit_mcp_router.tool(name="search")
async def mcp_tool_search(
    query: str | None = None,
    tags: list[str] | None = None,
    status: str | None = None,
    notebook: str | None = None,
    updated_after: str | None = None,
    limit: int = 10,
    cursor: str | None = None,
) -> dict[str, Any]:
    """List or search notes (snippets only)."""
    require_mcp_read(get_current_mcp_auth())
    ctx = get_current_mcp_auth()
    skip = int(cursor) if cursor and cursor.isdigit() else 0
    async with mcp_db_session() as db:
        notes = await get_notes_by_user(
            db,
            ctx.user_id,
            skip=skip,
            limit=min(max(limit, 1), 100),
            search=query.strip() if query else None,
            status=status,
            notebook=notebook,
            tags=tags,
            updated_after=_parse_ts(updated_after),
        )
        results = []
        for n in notes:
            p = parse_note_body(n.body)
            results.append(
                {
                    "id": n.id,
                    "title": n.title,
                    "snippet": _snippet(n.body),
                    "tags": p.tags,
                    "status": p.status,
                    "updated_at": n.updated_at.isoformat(),
                    "score": 1.0,
                }
            )
        next_cursor = str(skip + limit) if len(notes) == limit else None
        return {"results": results, "next_cursor": next_cursor}


@flit_mcp_router.tool(name="read")
async def mcp_tool_read(
    id: str,
    include: list[str] | None = None,
) -> dict[str, Any]:
    """Read one note markdown body."""
    require_mcp_read(get_current_mcp_auth())
    ctx = get_current_mcp_auth()
    inc = set(include or [])
    async with mcp_db_session() as db:
        note = await get_note_or_404(db, id, ctx.user_id)
        out: dict[str, Any] = {
            "id": note.id,
            "title": note.title,
            "version": note.version,
            "body": note.body,
        }
        if "backlinks" in inc:
            rels = await list_relationships_for_note(db, note.id)
            out["backlinks"] = [
                {
                    "note_id": r.note_a_id if r.note_b_id == note.id else r.note_b_id,
                    "type": str(r.type),
                }
                for r in rels
            ]
        if "comments" in inc:
            rows = await db.execute(
                select(Comment).where(
                    Comment.note_id == note.id, Comment.resolved == False
                )
            )
            out["comments"] = [
                {"id": c.id, "body": c.body, "author": c.author, "anchor": c.anchor}
                for c in rows.scalars().all()
            ]
        if "proposals" in inc:
            props = await list_proposals(
                db, user_id=ctx.user_id, note_id=note.id, state=ProposalState.PENDING
            )
            out["pending_proposals"] = [
                {"id": p.id, "reason": p.reason, "base_version": p.base_version}
                for p in props
            ]
        return out


@flit_mcp_router.tool(name="write")
async def mcp_tool_write(
    reason: str,
    id: str | None = None,
    base_version: int | None = None,
    patch: str | None = None,
    content: str | None = None,
    mode: str = "propose",
) -> dict[str, Any]:
    """Propose or apply markdown edits."""
    ctx = get_current_mcp_auth()
    if mode == "apply":
        from flit_mcp.auth.dependencies import require_mcp_apply

        require_mcp_apply(ctx)
    else:
        require_mcp_propose(ctx)
    async with mcp_db_session() as db:
        return await mcp_write(
            db,
            ctx,
            note_id=id,
            base_version=base_version,
            patch=patch,
            content=content,
            reason=reason,
            mode=mode,
        )


@flit_mcp_router.tool(name="comment")
async def mcp_tool_comment(
    note_id: str,
    body: str,
    anchor: dict | None = None,
    reply_to: str | None = None,
    resolve: str | None = None,
) -> dict[str, Any]:
    """Create, reply, or resolve comments."""
    ctx = get_current_mcp_auth()
    require_mcp_propose(ctx)
    author = f"agent:{ctx.client_id or 'unknown'}"
    async with mcp_db_session() as db:
        if resolve:
            c = await get_comment_for_user(db, resolve, ctx.user_id)
            await update_comment(db, c, actor=author, resolved=True)
            return {"comment_id": c.id}
        row = await create_comment(
            db,
            user_id=ctx.user_id,
            note_id=note_id,
            body=body,
            author=author,
            anchor=anchor,
            reply_to=reply_to,
        )
        return {"comment_id": row.id}


@flit_mcp_router.tool(name="changes")
async def mcp_tool_changes(
    since: int | None = None,
    types: list[str] | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Monotonic event feed."""
    require_mcp_read(get_current_mcp_auth())
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        events = await list_events(
            db,
            user_id=ctx.user_id,
            since_seq=since or 0,
            types=types,
            limit=limit,
        )
        return {
            "events": [
                {
                    "seq": e.seq,
                    "ts": e.ts.isoformat(),
                    "actor": e.actor,
                    "type": e.type,
                    "note_id": e.note_id,
                    "proposal_id": e.proposal_id,
                    "comment_id": e.comment_id,
                    "summary": e.summary,
                }
                for e in events
            ],
            "next_seq": events[-1].seq if events else (since or 0),
        }


@flit_mcp_router.tool(name="review")
async def mcp_tool_review(
    state: str = "pending",
    note_id: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """List proposals for agent feedback."""
    require_mcp_read(get_current_mcp_auth())
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        props = await list_proposals(
            db, user_id=ctx.user_id, state=state, note_id=note_id, limit=limit
        )
        items = []
        for p in props:
            title = "New note"
            if p.note_id:
                n = await db.get(Note, p.note_id)
                if n:
                    title = n.title
            elif p.full_content:
                title = parse_note_body(p.full_content).title
            items.append(
                {
                    "id": p.id,
                    "note_id": p.note_id,
                    "title": title,
                    "reason": p.reason,
                    "state": p.state,
                    "created_at": p.created_at.isoformat() if p.created_at else None,
                    "user_note": p.user_note,
                }
            )
        return {"proposals": items}