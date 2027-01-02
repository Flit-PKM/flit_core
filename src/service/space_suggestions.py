"""Pending line suggestions. Accepted markdown stays canonical until accept."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError, ValidationError
from models.mcp_api_key import McpApiKey
from models.mcp_refresh_token import McpRefreshToken
from models.space import FileSuggestion, SpaceFile
from service.mcp_connection import _resolve_client_name
from service.space_files import get_file, get_owned_space, put_file
from service.space_frontmatter import append_frontmatter_list_value
from service.space_parse import (
    RELATIONSHIP_TYPES,
    body_start_line,
    decode_note_bytes,
    encode_note_text,
    note_body,
)
from service.space_ulid import new_ulid

OPS = frozenset({"replace", "delete", "insert_after"})


def split_lines(text: str) -> tuple[list[str], str]:
    nl = "\r\n" if "\r\n" in text else "\n"
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    return ([] if norm == "" else norm.split("\n"), nl)


def add_relationship(text: str, rel_type: str, target: str) -> str:
    if rel_type not in RELATIONSHIP_TYPES:
        raise ValidationError("unknown relationship type")
    link = target if target.startswith("[[") else f"[[{target}]]"
    return append_frontmatter_list_value(text, rel_type, link)


def _require_single_line(value: str, field: str) -> str:
    if "\n" in value or "\r" in value:
        raise ValidationError(f"{field} must be a single line")
    return value


def current_expected(lines: list[str], op: str, line: int) -> str | None:
    if op == "insert_after" and line == -1:
        return ""
    if 0 <= line < len(lines):
        return lines[line]
    return None


def mcp_line_to_absolute(text: str, op: str, line: int) -> int:
    start = body_start_line(text)
    if op == "insert_after" and line == -1:
        return start - 1 if start else -1
    if line < 0:
        raise ValidationError("line must be a 0-based body line, or -1 for insert_after")
    return line + start


def absolute_line_to_mcp(text: str, op: str, line: int) -> int:
    start = body_start_line(text)
    if op == "insert_after" and (line == -1 or (start and line == start - 1)):
        return -1
    return line - start


def shift_pending_line(accepted_op: str, accepted_line: int, pending_line: int) -> int | None:
    """New line for a surviving suggestion, or None if the accepted edit deleted it."""
    if accepted_op == "replace":
        return pending_line
    if accepted_op == "insert_after":
        if accepted_line == -1:
            return pending_line + 1 if pending_line >= 0 else pending_line
        return pending_line + 1 if pending_line > accepted_line else pending_line
    if accepted_op == "delete":
        if pending_line == accepted_line:
            return None
        return pending_line - 1 if pending_line > accepted_line else pending_line
    return pending_line


def apply_op(text: str, op: str, line: int, expected: str, new_text: str | None) -> str | None:
    lines, nl = split_lines(text)
    current = current_expected(lines, op, line)
    if current is None or current != expected:
        return None
    if op == "replace":
        lines[line] = new_text or ""
    elif op == "delete":
        del lines[line]
    elif op == "insert_after":
        lines.insert(0 if line == -1 else line + 1, new_text or "")
    else:
        raise ValidationError("op must be replace, delete, or insert_after")
    return nl.join(lines)


async def propose_suggestion(
    session: AsyncSession,
    space_id: str,
    file_id: str,
    *,
    op: str,
    line: int,
    expected: str,
    new_text: str | None,
    created_by: str,
) -> FileSuggestion:
    if op not in OPS:
        raise ValidationError("op must be replace, delete, or insert_after")
    _require_single_line(expected, "expected")
    if op != "delete":
        if new_text is None:
            raise ValidationError("new_text is required")
        _require_single_line(new_text, "new_text")
    row = await get_file(session, space_id, file_id)
    lines, _nl = split_lines(decode_note_bytes(row.raw_bytes))
    current = current_expected(lines, op, line)
    if current is None or current != expected:
        raise ValidationError("expected text does not match the current line")
    suggestion = FileSuggestion(
        id=new_ulid(),
        space_id=space_id,
        file_id=file_id,
        op=op,
        line=line,
        expected=expected,
        new_text=new_text,
        base_sha256=row.content_sha256,
        created_by=created_by,
    )
    session.add(suggestion)
    await session.flush()
    return suggestion


async def _drop_if_stale(session: AsyncSession, suggestion: FileSuggestion) -> bool:
    row = await session.get(SpaceFile, suggestion.file_id)
    if row is None:
        await session.delete(suggestion)
        return True
    lines, _nl = split_lines(decode_note_bytes(row.raw_bytes))
    current = current_expected(lines, suggestion.op, suggestion.line)
    if current is None or current != suggestion.expected:
        await session.delete(suggestion)
        return True
    return False


async def list_suggestions(
    session: AsyncSession, space_id: str, file_id: str | None = None
) -> list[FileSuggestion]:
    stmt = select(FileSuggestion).where(FileSuggestion.space_id == space_id)
    if file_id:
        stmt = stmt.where(FileSuggestion.file_id == file_id)
    rows = list((await session.execute(stmt.order_by(FileSuggestion.created_at))).scalars().all())
    kept: list[FileSuggestion] = []
    for suggestion in rows:
        if not await _drop_if_stale(session, suggestion):
            kept.append(suggestion)
    await session.flush()
    return kept


async def created_by_name(session: AsyncSession, created_by: str) -> str | None:
    method, _, ident = created_by.partition(":")
    if not ident.isdigit():
        return None
    if method == "mcp_api_key":
        row = await session.get(McpApiKey, int(ident))
        return row.name if row else None
    if method == "mcp_oauth":
        row = await session.get(McpRefreshToken, int(ident))
        if row is None:
            return None
        return await _resolve_client_name(
            session, client_id=row.client_id, client_name=row.client_name
        )
    return None


async def suggestion_reads(session: AsyncSession, rows: list[FileSuggestion]) -> list[dict]:
    out = []
    for row in rows:
        out.append(
            {
                "id": row.id,
                "file_id": row.file_id,
                "op": row.op,
                "line": row.line,
                "expected": row.expected,
                "new_text": row.new_text,
                "base_sha256": row.base_sha256,
                "created_by": row.created_by,
                "created_by_name": await created_by_name(session, row.created_by),
            }
        )
    return out


async def get_suggestion(session: AsyncSession, space_id: str, suggestion_id: str) -> FileSuggestion:
    row = await session.get(FileSuggestion, suggestion_id)
    if row is None or row.space_id != space_id:
        raise NotFoundError("suggestion not found")
    return row


async def get_owned_suggestion(
    session: AsyncSession, suggestion_id: str, user_id: int
) -> FileSuggestion:
    row = await session.get(FileSuggestion, suggestion_id)
    if row is None:
        raise NotFoundError("suggestion not found")
    await get_owned_space(session, row.space_id, user_id)
    return row


async def accept_suggestion(
    session: AsyncSession, space_id: str, suggestion_id: str, *, actor: str = "user"
) -> dict:
    suggestion = await get_suggestion(session, space_id, suggestion_id)
    if await _drop_if_stale(session, suggestion):
        await session.flush()
        return {"status": "stale", "id": suggestion_id}
    row = await get_file(session, space_id, suggestion.file_id)
    updated = apply_op(
        decode_note_bytes(row.raw_bytes),
        suggestion.op,
        suggestion.line,
        suggestion.expected,
        suggestion.new_text,
    )
    if updated is None:
        await session.delete(suggestion)
        await session.flush()
        return {"status": "stale", "id": suggestion_id}
    written = await put_file(
        session,
        space_id,
        row.path,
        encode_note_text(updated),
        file_id=row.id,
        actor=actor,
        base_sha256=row.content_sha256,
    )
    await session.delete(suggestion)
    await remap_pending_after_accept(
        session, written.id, suggestion.op, suggestion.line, written.content_sha256
    )
    await session.flush()
    return {
        "status": "accepted",
        "id": suggestion_id,
        "file_id": written.id,
        "content_sha256": written.content_sha256,
    }


async def remap_pending_after_accept(
    session: AsyncSession,
    file_id: str,
    accepted_op: str,
    accepted_line: int,
    new_sha256: str,
) -> None:
    rows = list(
        (
            await session.execute(select(FileSuggestion).where(FileSuggestion.file_id == file_id))
        )
        .scalars()
        .all()
    )
    for pending in rows:
        shifted = shift_pending_line(accepted_op, accepted_line, pending.line)
        if shifted is None:
            await session.delete(pending)
            continue
        pending.line = shifted
        pending.base_sha256 = new_sha256
        await _drop_if_stale(session, pending)


async def remap_pending_after_write(
    session: AsyncSession,
    file_id: str,
    old_text: str,
    new_text: str,
    new_sha256: str,
) -> None:
    """Shift pending body suggestions when a write changes frontmatter line count.

    Direct body edits that change the body line count are left alone; listing
    drops those whose expected text no longer matches.
    """
    old_body_lines, _nl = split_lines(note_body(old_text))
    new_body_lines, _nl = split_lines(note_body(new_text))
    if len(old_body_lines) != len(new_body_lines):
        return
    old_start = body_start_line(old_text)
    new_start = body_start_line(new_text)
    delta = new_start - old_start
    if delta == 0:
        return
    rows = list(
        (
            await session.execute(select(FileSuggestion).where(FileSuggestion.file_id == file_id))
        )
        .scalars()
        .all()
    )
    for pending in rows:
        if pending.op == "insert_after" and pending.line == -1:
            pending.base_sha256 = new_sha256
            continue
        if pending.line >= old_start:
            pending.line += delta
        pending.base_sha256 = new_sha256
    await session.flush()


async def reject_suggestion(session: AsyncSession, space_id: str, suggestion_id: str) -> dict:
    suggestion = await get_suggestion(session, space_id, suggestion_id)
    await session.delete(suggestion)
    await session.flush()
    return {"status": "rejected", "id": suggestion_id}


async def apply_suggestion_now(
    session: AsyncSession,
    space_id: str,
    file_id: str,
    *,
    op: str,
    line: int,
    expected: str,
    new_text: str | None,
    actor: str,
) -> dict:
    suggestion = await propose_suggestion(
        session,
        space_id,
        file_id,
        op=op,
        line=line,
        expected=expected,
        new_text=new_text,
        created_by=actor,
    )
    return await accept_suggestion(session, space_id, suggestion.id, actor=actor)
