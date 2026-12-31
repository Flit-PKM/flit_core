"""MCP tools for Flit PKM — six agent verbs on flit_mcp_router."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import ConflictError, NotFoundError, ValidationError
from flit_mcp.auth.contextvar import get_current_mcp_auth
from flit_mcp.auth.dependencies import require_mcp_apply, require_mcp_propose
from flit_mcp.db import mcp_db_session
from flit_mcp.errors import note_not_found
from flit_mcp.graph import normalize_return_format, query_note_graph
from flit_mcp.note_response import (
    DEFAULT_LIST_SNIPPET_CHARS,
    normalize_return_mode,
    shape_note_dict,
)
from flit_mcp.router_setup import flit_mcp_router
from flit_mcp.serialize import dump_model
from models.note import Note, NoteType
from models.relationship import RelationshipType
from schemas.category import CategoryCreate, CategoryRead
from schemas.note import NoteCreate, NoteRead
from schemas.note_category import NoteCategoryCreate
from schemas.note_line_edit import NoteLineEditPropose
from schemas.relationship import RelationshipCreate, RelationshipRead
from service.category import create_category as create_category_svc
from service.category import get_category_by_name
from service.note import (
    create_note as create_note_svc,
    delete_note as delete_note_svc,
    get_note_or_404,
    get_notes_by_user,
)
from service.note_category import link_note_category, list_categories_for_note
from service.note_line_edit import (
    accept_line_edits,
    edit_to_read,
    list_line_edits,
    pending_count,
    pending_counts_for_notes,
    propose_line_edit,
    reject_line_edits,
    split_lines,
)
from service.relationship import (
    create_relationship as create_relationship_svc,
    filter_relationships_with_active_peers,
    list_relationships_for_note,
)

SortByField = Literal["updated_at", "created_at", "title"]
SortOrder = Literal["asc", "desc"]
ReviewAction = Literal["list", "accept", "reject"]
EditOp = Literal["replace", "delete", "insert_after"]
EditTarget = Literal["title", "body"]


def _parse_optional_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _normalize_sort_by(value: str) -> SortByField:
    if value not in ("updated_at", "created_at", "title"):
        raise ValidationError("sort_by must be one of: updated_at, created_at, title")
    return value  # type: ignore[return-value]


def _normalize_sort_order(value: str) -> SortOrder:
    if value not in ("asc", "desc"):
        raise ValidationError("sort_order must be asc or desc")
    return value  # type: ignore[return-value]


async def _get_owned_note(db: AsyncSession, note_id: int, user_id: int) -> Note:
    try:
        return await get_note_or_404(db, note_id, user_id)
    except NotFoundError:
        raise note_not_found(note_id) from None


async def _note_graph_fields(
    db: AsyncSession, note_id: int, user_id: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    categories_raw = await list_categories_for_note(db, note_id)
    categories = [
        dump_model(CategoryRead.model_validate(c))
        for c in categories_raw
        if c.user_id == user_id
    ]
    relationships_raw = await list_relationships_for_note(
        db, note_id, skip=0, limit=1000
    )
    filtered_rels = await filter_relationships_with_active_peers(
        db, note_id, user_id, relationships_raw
    )
    relationships = [dump_model(RelationshipRead.model_validate(r)) for r in filtered_rels]
    return categories, relationships


async def _read_payload(
    db: AsyncSession,
    note: Note,
    user_id: int,
    *,
    return_mode: str = "full",
    max_content_chars: int | None = None,
) -> dict[str, Any]:
    mode = normalize_return_mode(return_mode)
    edits = await list_line_edits(db, note.id, user_id)
    categories, relationships = await _note_graph_fields(db, note.id, user_id)
    payload = dump_model(NoteRead.model_validate(note))
    payload["markdown"] = payload.get("content") or ""
    payload["line_count"] = len(split_lines(note.content))
    payload["pending_count"] = len(edits)
    payload["pending"] = [dump_model(edit_to_read(e)) for e in edits]
    payload["categories"] = categories
    payload["relationships"] = relationships
    shaped = shape_note_dict(
        payload,
        return_mode=mode,
        max_content_chars=max_content_chars,
    )
    if mode == "metadata":
        shaped.pop("markdown", None)
    elif mode == "snippet":
        shaped["markdown"] = shaped.get("content") or ""
    elif max_content_chars is not None:
        shaped["markdown"] = shaped.get("content") or ""
    return shaped


@flit_mcp_router.tool()
async def search(
    query: Annotated[
        str | None,
        Field(description="Full-text search in title and accepted content."),
    ] = None,
    category: Annotated[
        str | None,
        Field(description="Exact category name filter."),
    ] = None,
    linked_to: Annotated[
        int | None,
        Field(description="If set, search the relationship graph starting from this note id."),
    ] = None,
    relation_type: Annotated[
        str | None,
        Field(
            description=(
                "Optional graph filter: FOLLOWS_ON, SIMILAR_TO, CONTRADICTS, "
                "REFERENCES, RELATED_TO. Used with linked_to."
            )
        ),
    ] = None,
    max_depth: Annotated[
        int, Field(description="Graph depth when linked_to is set (1–3).", ge=1, le=3)
    ] = 2,
    skip: Annotated[int, Field(description="Notes to skip (list search only).", ge=0)] = 0,
    limit: Annotated[
        int, Field(description="Maximum notes to return (1–100).", ge=1, le=100)
    ] = 20,
    pinned_only: Annotated[bool, Field(description="When true, only pinned notes.")] = False,
    updated_after: Annotated[
        str | None, Field(description="ISO datetime lower bound on updated_at.")
    ] = None,
    updated_before: Annotated[
        str | None, Field(description="ISO datetime upper bound on updated_at.")
    ] = None,
    sort_by: Annotated[
        str, Field(description="Sort field: updated_at, created_at, or title.")
    ] = "updated_at",
    sort_order: Annotated[str, Field(description="Sort direction: asc or desc.")] = "desc",
    return_mode: Annotated[
        str, Field(description="Content shape: full, metadata, or snippet.")
    ] = "snippet",
    return_format: Annotated[
        str, Field(description="Graph shape when linked_to is set: flat or tree.")
    ] = "flat",
    max_content_chars: Annotated[
        int | None, Field(description="Truncate content in full/snippet modes.")
    ] = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Find notes by text, category, or relationship graph.

    Requires read scope. Meaning-based search is not implemented yet; `query` uses
    the current prefix/substring/fuzzy index. Returns accepted note text only.
    """
    ctx = get_current_mcp_auth()
    mode = normalize_return_mode(return_mode)
    async with mcp_db_session() as db:
        if linked_to is not None:
            await _get_owned_note(db, linked_to, ctx.user_id)
            graph = await query_note_graph(
                db,
                ctx.user_id,
                linked_to,
                relation_type=relation_type,
                max_depth=max_depth,
                limit=limit,
                return_mode=mode,
                return_format=normalize_return_format(return_format),
                max_content_chars=max_content_chars,
            )
            return graph

        notes = await get_notes_by_user(
            db,
            ctx.user_id,
            skip=skip,
            limit=limit,
            category_name=category.strip() if category else None,
            search=query.strip() if query else None,
            pinned_only=pinned_only,
            updated_after=_parse_optional_datetime(updated_after),
            updated_before=_parse_optional_datetime(updated_before),
            sort_by=_normalize_sort_by(sort_by),
            sort_order=_normalize_sort_order(sort_order),
        )
        counts = await pending_counts_for_notes(db, [n.id for n in notes])
        shaped = []
        for n in notes:
            d = dump_model(NoteRead.model_validate(n))
            d["pending_count"] = counts.get(n.id, 0)
            shaped.append(
                shape_note_dict(
                    d,
                    return_mode=mode,
                    max_content_chars=max_content_chars,
                    snippet_chars=DEFAULT_LIST_SNIPPET_CHARS,
                )
            )
        return shaped


@flit_mcp_router.tool()
async def read(
    note_id: Annotated[int, Field(description="Note id from search.")],
    return_mode: Annotated[
        str, Field(description="Content shape: full, metadata, or snippet.")
    ] = "full",
    max_content_chars: Annotated[
        int | None, Field(description="Truncate markdown in full/snippet modes.")
    ] = None,
) -> dict[str, Any]:
    """Read accepted markdown for a note, plus pending-edit status.

    Requires read scope. `markdown` is the accepted body. Pending proposals are
    listed separately and are not applied until review accept.
    Line indexes for edit are 0-based splits of `markdown` on newline.
    """
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        note = await _get_owned_note(db, note_id, ctx.user_id)
        return await _read_payload(
            db,
            note,
            ctx.user_id,
            return_mode=return_mode,
            max_content_chars=max_content_chars,
        )


@flit_mcp_router.tool()
async def write(
    title: Annotated[str, Field(description="Note title.", min_length=1)],
    content: Annotated[str, Field(description="Accepted markdown body.", min_length=1)],
    categories: Annotated[
        list[str] | None,
        Field(description="Category names to attach. Missing names are created."),
    ] = None,
    related_to: Annotated[
        list[int] | None,
        Field(description="Note ids to link with RELATED_TO after create."),
    ] = None,
    relationship_type: Annotated[
        str, Field(description="Relationship type used with related_to.")
    ] = "RELATED_TO",
    pinned: Annotated[bool, Field(description="Pin the note.")] = False,
    color: Annotated[str, Field(description="Display color.")] = "",
) -> dict[str, Any]:
    """Create a new note with accepted markdown. Requires apply scope.

    Optional categories and relationships are applied immediately. Body edits
    after create go through edit + review, not a full rewrite.
    """
    ctx = get_current_mcp_auth()
    require_mcp_apply(ctx)
    if relationship_type not in RelationshipType.__members__:
        raise ValidationError(
            "relationship_type must be one of: FOLLOWS_ON, SIMILAR_TO, "
            "CONTRADICTS, REFERENCES, RELATED_TO"
        )
    async with mcp_db_session() as db:
        note = await create_note_svc(
            db,
            NoteCreate(
                title=title,
                content=content,
                type=NoteType.BASE,
                pinned=pinned,
                color=color,
                user_id=ctx.user_id,
            ),
        )
        for name in categories or []:
            cleaned = name.strip()
            if not cleaned:
                continue
            cat = await get_category_by_name(db, ctx.user_id, cleaned)
            if cat is None:
                cat = await create_category_svc(
                    db, CategoryCreate(name=cleaned), ctx.user_id
                )
            try:
                await link_note_category(
                    db,
                    NoteCategoryCreate(note_id=note.id, category_id=cat.id),
                    ctx.user_id,
                )
            except ConflictError:
                pass
        for peer_id in related_to or []:
            try:
                await create_relationship_svc(
                    db,
                    RelationshipCreate(
                        note_a_id=note.id,
                        note_b_id=peer_id,
                        type=RelationshipType(relationship_type),
                    ),
                    ctx.user_id,
                )
            except ConflictError:
                pass
        return await _read_payload(db, note, ctx.user_id)


@flit_mcp_router.tool()
async def edit(
    note_id: Annotated[int, Field(description="Note id to propose a change on.")],
    op: Annotated[EditOp, Field(description="replace, delete, or insert_after.")],
    expected: Annotated[
        str,
        Field(
            description=(
                "Accepted text that must still match: the target line, the neighbor "
                "line for insert_after, or the current title."
            )
        ),
    ],
    new_text: Annotated[
        str | None,
        Field(description="Replacement or inserted single line. Omit for delete."),
    ] = None,
    line: Annotated[
        int | None,
        Field(description="0-based accepted line index for replace/delete."),
    ] = None,
    after_line: Annotated[
        int | None,
        Field(description="Insert after this accepted line; -1 inserts at the start."),
    ] = None,
    target: Annotated[
        EditTarget, Field(description="body (default) or title.")
    ] = "body",
) -> dict[str, Any]:
    """Propose a single-line splice. Requires propose scope (or apply).

    Accepted markdown does not change until review accept. One pending op is kept
    per title, per line, and per insert-after anchor; a new edit replaces that slot.
    Stale `expected` text is rejected — call read and retry.
    """
    ctx = get_current_mcp_auth()
    require_mcp_propose(ctx)
    async with mcp_db_session() as db:
        await _get_owned_note(db, note_id, ctx.user_id)
        note, pending = await propose_line_edit(
            db,
            note_id,
            ctx.user_id,
            NoteLineEditPropose(
                op=op,
                expected=expected,
                new_text=new_text,
                line=line,
                after_line=after_line,
                target=target,
            ),
        )
        count = await pending_count(db, note_id)
        return {
            "note_id": note.id,
            "version": note.version,
            "pending_count": count,
            "edit": dump_model(edit_to_read(pending)),
        }


@flit_mcp_router.tool()
async def review(
    note_id: Annotated[int, Field(description="Note id whose pending edits to review.")],
    action: Annotated[
        ReviewAction,
        Field(description="list (default), accept, or reject."),
    ] = "list",
    slot_kind: Annotated[
        str | None,
        Field(description="Optional slot: title, line, or insert_after."),
    ] = None,
    anchor: Annotated[
        int | None,
        Field(description="Slot anchor. Required with slot_kind to accept/reject one edit."),
    ] = None,
) -> dict[str, Any]:
    """List pending edits, or accept/reject them.

    Read tokens may list. Accept and reject require apply scope.
    Omit slot_kind/anchor to accept or reject every pending edit on the note.
    To change a proposal, call edit again on the same slot.
    """
    ctx = get_current_mcp_auth()
    if action not in ("list", "accept", "reject"):
        raise ValidationError("action must be list, accept, or reject")
    if action in ("accept", "reject"):
        require_mcp_apply(ctx)
    async with mcp_db_session() as db:
        note = await _get_owned_note(db, note_id, ctx.user_id)
        if action == "list":
            edits = await list_line_edits(db, note_id, ctx.user_id)
            return {
                "note_id": note.id,
                "version": note.version,
                "pending_count": len(edits),
                "edits": [dump_model(edit_to_read(e)) for e in edits],
            }
        if action == "accept":
            note = await accept_line_edits(
                db,
                note_id,
                ctx.user_id,
                slot_kind=slot_kind,
                anchor=anchor,
            )
        else:
            note = await reject_line_edits(
                db,
                note_id,
                ctx.user_id,
                slot_kind=slot_kind,
                anchor=anchor,
            )
        return await _read_payload(db, note, ctx.user_id)


@flit_mcp_router.tool()
async def delete(
    note_id: Annotated[int, Field(description="Note id to soft-delete.")],
) -> dict[str, bool]:
    """Soft-delete a note and drop its pending edits. Requires apply scope."""
    ctx = get_current_mcp_auth()
    require_mcp_apply(ctx)
    async with mcp_db_session() as db:
        await _get_owned_note(db, note_id, ctx.user_id)
        await delete_note_svc(db, note_id, ctx.user_id)
        return {"deleted": True}
