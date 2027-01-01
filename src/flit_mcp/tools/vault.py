"""MCP vault tools."""

from typing import Annotated, Any, Literal

from pydantic import Field

from exceptions import AuthorizationError, ValidationError
from flit_mcp.auth.contextvar import get_current_mcp_auth
from flit_mcp.auth.dependencies import require_mcp_apply, require_mcp_propose
from flit_mcp.db import mcp_db_session
from flit_mcp.router_setup import flit_mcp_router
from service.vault_files import (
    append_note,
    get_file_by_path,
    get_owned_file,
    get_owned_vault,
    list_vaults,
    put_file,
)
from service.vault_index import file_links
from service.vault_parse import decode_note_bytes
from service.vault_search import search_owned
from service.vault_suggestions import (
    accept_suggestion,
    apply_suggestion_now,
    get_owned_suggestion,
    list_suggestions,
    propose_suggestion,
    reject_suggestion,
)

EditOp = Literal["replace", "delete", "insert_after"]
ReviewAction = Literal["list", "accept", "reject"]


async def _create_vault_id(db, user_id: int, vault_id: str | None) -> str:
    if vault_id:
        await get_owned_vault(db, vault_id, user_id)
        return vault_id
    vaults = await list_vaults(db, user_id)
    if len(vaults) == 1:
        return vaults[0].id
    raise ValidationError("vault_id is required when the account has more than one vault")


async def _owned_file(db, user_id: int, file_id: str, vault_id: str | None):
    row = await get_owned_file(db, file_id, user_id)
    if vault_id and row.vault_id != vault_id:
        raise ValidationError("file is not in that vault")
    return row


def _file_payload(row) -> dict[str, Any]:
    return {
        "file_id": row.id,
        "vault_id": row.vault_id,
        "path": row.path,
        "content_sha256": row.content_sha256,
        "pinned": row.pinned,
        "content": decode_note_bytes(row.raw_bytes),
    }


@flit_mcp_router.tool()
async def search(
    query: Annotated[str, Field(description="Keyword query over path, title, body, and tags.")],
    vault_id: Annotated[str | None, Field(description="Optional vault ULID filter.")] = None,
) -> list[dict[str, Any]]:
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        return await search_owned(db, ctx.user_id, query, vault_id)


@flit_mcp_router.tool()
async def read(
    file_id: Annotated[str | None, Field(description="File ULID.")] = None,
    path: Annotated[str | None, Field(description="Vault-relative path.")] = None,
    vault_id: Annotated[str | None, Field(description="Vault ULID. Required with path when the account has more than one vault.")] = None,
) -> dict[str, Any]:
    ctx = get_current_mcp_auth()
    if not file_id and not path:
        raise ValidationError("file_id or path is required")
    async with mcp_db_session() as db:
        if file_id:
            return _file_payload(await _owned_file(db, ctx.user_id, file_id, vault_id))
        vid = await _create_vault_id(db, ctx.user_id, vault_id)
        return _file_payload(await get_file_by_path(db, vid, path or ""))


@flit_mcp_router.tool()
async def links(
    file_id: Annotated[str, Field(description="File ULID.")],
    vault_id: Annotated[str | None, Field(description="Optional vault ULID check.")] = None,
) -> dict[str, Any]:
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        row = await _owned_file(db, ctx.user_id, file_id, vault_id)
        data = await file_links(db, row.vault_id, file_id)
        return {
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
    line: Annotated[int, Field(description="0-based line index. insert_after may use -1.")],
    expected: Annotated[str, Field(description="Current text of that line.")],
    new_text: Annotated[str | None, Field(description="Replacement or inserted line.")] = None,
    apply: Annotated[bool, Field(description="Apply immediately. Requires apply scope.")] = False,
    vault_id: Annotated[str | None, Field(description="Optional vault ULID check.")] = None,
) -> dict[str, Any]:
    ctx = get_current_mcp_auth()
    require_mcp_propose(ctx)
    if apply and not ctx.allows_apply():
        raise AuthorizationError("apply=true requires apply scope.")
    actor = f"{ctx.auth_method}:{ctx.user_id}"
    async with mcp_db_session() as db:
        row = await _owned_file(db, ctx.user_id, file_id, vault_id)
        if apply:
            return await apply_suggestion_now(
                db, row.vault_id, file_id, op=op, line=line, expected=expected, new_text=new_text, actor=actor
            )
        suggestion = await propose_suggestion(
            db, row.vault_id, file_id, op=op, line=line, expected=expected, new_text=new_text, created_by=actor
        )
        return {"status": "pending", "id": suggestion.id, "file_id": file_id}


@flit_mcp_router.tool()
async def review(
    action: Annotated[ReviewAction, Field(description="list, accept, or reject.")],
    suggestion_id: Annotated[str | None, Field(description="Required for accept or reject.")] = None,
    file_id: Annotated[str | None, Field(description="Optional file filter for list.")] = None,
    vault_id: Annotated[str | None, Field(description="Optional vault ULID filter for list.")] = None,
) -> dict[str, Any]:
    ctx = get_current_mcp_auth()
    async with mcp_db_session() as db:
        if action == "list":
            if file_id:
                row = await _owned_file(db, ctx.user_id, file_id, vault_id)
                rows = await list_suggestions(db, row.vault_id, file_id)
            else:
                vaults = (
                    [await get_owned_vault(db, vault_id, ctx.user_id)]
                    if vault_id
                    else await list_vaults(db, ctx.user_id)
                )
                rows = []
                for vault in vaults:
                    rows.extend(await list_suggestions(db, vault.id, None))
            return {
                "suggestions": [
                    {
                        "id": row.id,
                        "file_id": row.file_id,
                        "op": row.op,
                        "line": row.line,
                        "expected": row.expected,
                        "new_text": row.new_text,
                    }
                    for row in rows
                ]
            }
        require_mcp_apply(ctx)
        if not suggestion_id:
            raise ValidationError("suggestion_id is required")
        suggestion = await get_owned_suggestion(db, suggestion_id, ctx.user_id)
        if action == "accept":
            return await accept_suggestion(
                db, suggestion.vault_id, suggestion_id, actor=f"{ctx.auth_method}:{ctx.user_id}"
            )
        return await reject_suggestion(db, suggestion.vault_id, suggestion_id)


@flit_mcp_router.tool()
async def create_note(
    path: Annotated[str, Field(description="Vault-relative .md path.")],
    content: Annotated[str, Field(description="Raw Markdown.")],
    vault_id: Annotated[str | None, Field(description="Vault ULID. Defaults to the only vault.")] = None,
) -> dict[str, Any]:
    ctx = get_current_mcp_auth()
    require_mcp_apply(ctx)
    async with mcp_db_session() as db:
        vid = await _create_vault_id(db, ctx.user_id, vault_id)
        row = await put_file(db, vid, path, content.encode("utf-8"), actor=f"{ctx.auth_method}:{ctx.user_id}")
        return _file_payload(row)


@flit_mcp_router.tool()
async def append_note(
    file_id: Annotated[str, Field(description="Existing note to follow.")],
    path: Annotated[str, Field(description="Path for the new note.")],
    content: Annotated[str, Field(description="Raw Markdown for the new note.")] = "",
    vault_id: Annotated[str | None, Field(description="Optional vault ULID check.")] = None,
) -> dict[str, Any]:
    ctx = get_current_mcp_auth()
    require_mcp_apply(ctx)
    async with mcp_db_session() as db:
        row = await _owned_file(db, ctx.user_id, file_id, vault_id)
        created = await append_note(
            db, row.vault_id, file_id, path, content.encode("utf-8"), actor=f"{ctx.auth_method}:{ctx.user_id}"
        )
        return _file_payload(created)
