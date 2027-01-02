"""MCP space tools."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from exceptions import AuthorizationError, ValidationError
from flit_mcp.auth.contextvar import get_current_mcp_auth
from flit_mcp.auth.dependencies import require_mcp_apply, require_mcp_propose
from flit_mcp.db import mcp_db_session
from flit_mcp.router_setup import flit_mcp_router
from service.space_access import (
    default_allowed_space,
    list_agent_space_ids,
    require_agent_space,
)
from service.space_files import (
    apply_note_meta,
    get_file,
    get_file_by_path,
    get_owned_file,
    get_owned_space,
    get_space,
    list_spaces,
    patch_note_meta,
    put_file,
    reject_frontmatter_content,
    resolve_space_ref,
    tags_for_files,
)
from service.space_index import file_links, note_title
from service.space_parse import decode_note_bytes, encode_note_text, note_body
from service.space_search import search_owned
from service.space_suggestions import (
    absolute_line_to_mcp,
    accept_suggestion,
    apply_suggestion_now,
    get_owned_suggestion,
    list_suggestions,
    mcp_line_to_absolute,
    propose_suggestion,
    reject_suggestion,
    suggestion_reads,
)

EditOp = Literal["replace", "delete", "insert_after"]
ReviewAction = Literal["list", "accept", "reject"]
RelationshipType = Literal[
    "follows", "contradicts", "supports", "similar_to", "references", "related"
]


class RelationshipIn(BaseModel):
    type: RelationshipType
    note_id: str


async def _owned_file(db, ctx, file_id: str, space_id: str | None):
    row = await get_owned_file(db, file_id, ctx.user_id)
    if space_id and row.space_id != space_id:
        raise ValidationError("file is not in that space")
    await require_agent_space(db, ctx, row.space_id)
    return row


async def _relationship_reads(db, space_id: str, file_id: str) -> tuple[list[dict], list[dict]]:
    data = await file_links(db, space_id, file_id)
    outgoing = []
    for rel in data["relationships"]:
        title = None
        if rel.target_file_id:
            target = await get_file(db, space_id, rel.target_file_id)
            title = note_title(target.path, target.raw_bytes)
        outgoing.append(
            {"type": rel.rel_type, "note_id": rel.target_file_id, "title": title}
        )
    inverse = []
    for rel in data["inverse_relationships"]:
        source_id = rel["target_file_id"]
        title = None
        if source_id:
            source = await get_file(db, space_id, source_id)
            title = note_title(source.path, source.raw_bytes)
        inverse.append(
            {"type": rel["rel_type"], "note_id": source_id, "title": title}
        )
    return outgoing, inverse


async def _file_payload(db, row) -> dict[str, Any]:
    space = await get_space(db, row.space_id)
    text = decode_note_bytes(row.raw_bytes)
    tags = (await tags_for_files(db, [row.id]))[row.id]
    relationships, inverse = await _relationship_reads(db, row.space_id, row.id)
    return {
        "file_id": row.id,
        "space_id": row.space_id,
        "space_name": space.name,
        "path": row.path,
        "content_sha256": row.content_sha256,
        "pinned": row.pinned,
        "content": note_body(text),
        "tags": tags,
        "relationships": relationships,
        "inverse_relationships": inverse,
    }


def _rel_dicts(items: list[RelationshipIn] | list[dict] | None) -> list[dict]:
    out = []
    for item in items or []:
        if isinstance(item, dict):
            out.append({"type": item.get("type"), "note_id": item.get("note_id")})
        else:
            out.append(item.model_dump())
    return out


@flit_mcp_router.tool()
async def search(
    query: Annotated[str, Field(description="Search notes by path, title, body, and tags.")],
    space_id: Annotated[str | None, Field(description="Optional space ULID filter.")] = None,
) -> list[dict[str, Any]]:
    """Search notes in the spaces you can use. Search before writing so you do not create a duplicate."""
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        if space_id:
            await require_agent_space(db, ctx, space_id)
        allowed = await list_agent_space_ids(db, ctx.auth_method, int(ctx.credential_id) if ctx.credential_id else None)
        return await search_owned(db, ctx.user_id, query, space_id, allowed)


@flit_mcp_router.tool()
async def read(
    file_id: Annotated[str | None, Field(description="File ULID.")] = None,
    path: Annotated[str | None, Field(description="Space-relative path.")] = None,
    space_id: Annotated[str | None, Field(description="Space id or exact name. Path reads default to the oldest space.")] = None,
) -> dict[str, Any]:
    """Read a note. content is the Markdown body. tags and relationships are separate fields."""
    ctx = get_current_mcp_auth()
    if not file_id and not path:
        raise ValidationError("file_id or path is required")
    async with mcp_db_session() as db:
        if file_id:
            return await _file_payload(db, await _owned_file(db, ctx, file_id, space_id))
        space = (
            await resolve_space_ref(db, ctx.user_id, space_id)
            if space_id
            else await default_allowed_space(db, ctx)
        )
        await require_agent_space(db, ctx, space.id)
        return await _file_payload(db, await get_file_by_path(db, space.id, path or ""))


@flit_mcp_router.tool()
async def links(
    file_id: Annotated[str, Field(description="File ULID.")],
    space_id: Annotated[str | None, Field(description="Optional space ULID check.")] = None,
) -> dict[str, Any]:
    """List notes this note points to, notes that point here, and typed relationships."""
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        row = await _owned_file(db, ctx, file_id, space_id)
        space = await get_space(db, row.space_id)
        data = await file_links(db, row.space_id, file_id)
        return {
            "space_id": space.id,
            "space_name": space.name,
            "outgoing": [
                {
                    "link_kind": link.link_kind,
                    "raw_target": link.raw_target,
                    "target_file_id": link.target_file_id,
                }
                for link in data["outgoing"]
            ],
            "backlinks": [
                {
                    "source_file_id": link.source_file_id,
                    "raw_target": link.raw_target,
                }
                for link in data["backlinks"]
            ],
            "relationships": [
                {
                    "rel_type": rel.rel_type,
                    "target_file_id": rel.target_file_id,
                    "raw_target": rel.raw_target,
                }
                for rel in data["relationships"]
            ],
            "inverse_relationships": data["inverse_relationships"],
        }


@flit_mcp_router.tool()
async def suggest_edit(
    file_id: Annotated[str, Field(description="File ULID.")],
    op: Annotated[EditOp, Field(description="replace, delete, or insert_after.")],
    line: Annotated[int, Field(description="0-based body line from read. insert_after may use -1.")],
    expected: Annotated[str, Field(description="Current text of that body line.")],
    new_text: Annotated[str | None, Field(description="Replacement or inserted line.")] = None,
    apply: Annotated[bool, Field(description="Apply immediately. Requires apply scope.")] = False,
    space_id: Annotated[str | None, Field(description="Optional space ULID check.")] = None,
) -> dict[str, Any]:
    """Propose a single-line change to a note body. Line numbers match the content that read returns."""
    ctx = get_current_mcp_auth()
    require_mcp_propose(ctx)
    if apply and not ctx.allows_apply():
        raise AuthorizationError("apply=true requires apply scope.")
    actor = _actor(ctx)
    async with mcp_db_session() as db:
        row = await _owned_file(db, ctx, file_id, space_id)
        text = decode_note_bytes(row.raw_bytes)
        abs_line = mcp_line_to_absolute(text, op, line)
        if apply:
            result = await apply_suggestion_now(
                db, row.space_id, file_id, op=op, line=abs_line, expected=expected, new_text=new_text, actor=actor
            )
            return result
        suggestion = await propose_suggestion(
            db, row.space_id, file_id, op=op, line=abs_line, expected=expected, new_text=new_text, created_by=actor
        )
        return {"status": "pending", "id": suggestion.id, "file_id": file_id}


async def _mcp_suggestion_reads(db, rows) -> list[dict]:
    payload = await suggestion_reads(db, rows)
    out = []
    for item, row in zip(payload, rows, strict=True):
        file_row = await get_file(db, row.space_id, row.file_id)
        text = decode_note_bytes(file_row.raw_bytes)
        item = dict(item)
        item["line"] = absolute_line_to_mcp(text, row.op, row.line)
        out.append(item)
    return out


@flit_mcp_router.tool()
async def review(
    action: Annotated[ReviewAction, Field(description="list, accept, or reject.")],
    suggestion_id: Annotated[str | None, Field(description="Required for accept or reject.")] = None,
    file_id: Annotated[str | None, Field(description="Optional file filter for list.")] = None,
    space_id: Annotated[str | None, Field(description="Optional space ULID filter for list.")] = None,
) -> dict[str, Any]:
    """List pending suggestions, or accept or reject one. Listed line numbers match the note body."""
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        if action == "list":
            if file_id:
                row = await _owned_file(db, ctx, file_id, space_id)
                rows = await list_suggestions(db, row.space_id, file_id)
            else:
                if space_id:
                    await require_agent_space(db, ctx, space_id)
                    spaces = [await get_owned_space(db, space_id, ctx.user_id)]
                else:
                    allowed = set(
                        await list_agent_space_ids(
                            db,
                            ctx.auth_method,
                            int(ctx.credential_id) if ctx.credential_id else None,
                        )
                    )
                    spaces = [
                        space
                        for space in await list_spaces(db, ctx.user_id)
                        if space.id in allowed
                    ]
                rows = []
                for space in spaces:
                    rows.extend(await list_suggestions(db, space.id, None))
            return {"suggestions": await _mcp_suggestion_reads(db, rows)}
        require_mcp_apply(ctx)
        if not suggestion_id:
            raise ValidationError("suggestion_id is required")
        suggestion = await get_owned_suggestion(db, suggestion_id, ctx.user_id)
        await require_agent_space(db, ctx, suggestion.space_id)
        if action == "accept":
            return await accept_suggestion(
                db, suggestion.space_id, suggestion_id, actor=_actor(ctx)
            )
        return await reject_suggestion(db, suggestion.space_id, suggestion_id)


def _actor(ctx) -> str:
    ident = ctx.credential_id or str(ctx.user_id)
    return f"{ctx.auth_method}:{ident}"


@flit_mcp_router.tool()
async def create_note(
    path: Annotated[str, Field(description="Space-relative .md path.")],
    content: Annotated[str, Field(description="The note's Markdown body.")],
    space: Annotated[str | None, Field(description="Space id or exact name. Defaults to the oldest space.")] = None,
    follows: Annotated[str | None, Field(description="Existing note id this new note follows.")] = None,
    tags: Annotated[list[str] | None, Field(description="Tags to add. Reuse listed tags when you can. A new tag is created by using it.")] = None,
    relationships: Annotated[list[RelationshipIn] | None, Field(description="Connections to notes in the same space: follows, contradicts, supports, similar_to, references, related.")] = None,
) -> dict[str, Any]:
    """Create a note. content is the Markdown body. Use tags and relationships for those fields. follows creates a follow-on note."""
    ctx = get_current_mcp_auth()
    require_mcp_apply(ctx)
    reject_frontmatter_content(content)
    actor = _actor(ctx)
    rels = _rel_dicts(relationships)
    if follows:
        rels.append({"type": "follows", "note_id": follows})
    async with mcp_db_session() as db:
        if follows:
            followed = await _owned_file(db, ctx, follows, None)
            if space:
                target = await resolve_space_ref(db, ctx.user_id, space)
                if target.id != followed.space_id:
                    raise ValidationError("follows must be in the same space")
            else:
                target = await get_owned_space(db, followed.space_id, ctx.user_id)
        else:
            target = (
                await resolve_space_ref(db, ctx.user_id, space)
                if space
                else await default_allowed_space(db, ctx)
            )
        await require_agent_space(db, ctx, target.id)
        for rel in rels:
            related = await _owned_file(db, ctx, rel["note_id"], None)
            if related.space_id != target.id:
                raise ValidationError("relationship target must be in the same space")
        text = await apply_note_meta(
            db, target.id, content, tags=tags, relationships=rels
        )
        row = await put_file(
            db, target.id, path, encode_note_text(text), actor=actor
        )
        return await _file_payload(db, row)


@flit_mcp_router.tool()
async def update_note_meta(
    file_id: Annotated[str, Field(description="File ULID.")],
    add_tags: Annotated[list[str] | None, Field(description="Tags to add. Reuse listed tags when you can.")] = None,
    remove_tags: Annotated[list[str] | None, Field(description="Tags to remove from this note.")] = None,
    add_relationships: Annotated[list[RelationshipIn] | None, Field(description="Relationships to add: follows, contradicts, supports, similar_to, references, related.")] = None,
    remove_relationships: Annotated[list[RelationshipIn] | None, Field(description="Relationships to remove.")] = None,
    space_id: Annotated[str | None, Field(description="Optional space ULID check.")] = None,
) -> dict[str, Any]:
    """Add or remove tags and relationships on an existing note. Requires apply scope."""
    ctx = get_current_mcp_auth()
    require_mcp_apply(ctx)
    if not any([add_tags, remove_tags, add_relationships, remove_relationships]):
        raise ValidationError("add_tags, remove_tags, add_relationships, or remove_relationships is required")
    actor = _actor(ctx)
    async with mcp_db_session() as db:
        row = await _owned_file(db, ctx, file_id, space_id)
        add_rels = _rel_dicts(add_relationships)
        remove_rels = _rel_dicts(remove_relationships)
        for rel in add_rels + remove_rels:
            related = await _owned_file(db, ctx, rel["note_id"], None)
            if related.space_id != row.space_id:
                raise ValidationError("relationship target must be in the same space")
        updated = await patch_note_meta(
            db,
            row.space_id,
            file_id,
            add_tags=add_tags,
            remove_tags=remove_tags,
            add_relationships=add_rels,
            remove_relationships=remove_rels,
            actor=actor,
        )
        return await _file_payload(db, updated)
