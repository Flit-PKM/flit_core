"""Pending single-line splices against accepted note markdown.

Accepted `notes.content` stays the source of truth until review accept.
Each slot (title, line index, or insert-after anchor) holds at most one pending op.
"""

from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError, ValidationError
from logging_config import get_logger
from models.note import Note
from models.note_line_edit import LineEditOp, LineEditSlot, NoteLineEdit
from schemas.note import NoteUpdate
from schemas.note_line_edit import NoteLineEditPropose, NoteLineEditRead
from service.note import get_note_or_404, update_note
from service.note_persistence import flush_note

logger = get_logger(__name__)

TITLE_ANCHOR = -1


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def split_lines(content: str) -> list[str]:
    content = normalize_newlines(content)
    if content == "":
        return []
    return content.split("\n")


def join_lines(lines: list[str]) -> str:
    return "\n".join(lines)


def _require_single_line(value: str, field: str) -> str:
    value = normalize_newlines(value)
    if "\n" in value:
        raise ValidationError(f"{field} must be a single line (no newline characters)")
    return value


def edit_to_read(edit: NoteLineEdit) -> NoteLineEditRead:
    return NoteLineEditRead.model_validate(edit)


async def list_line_edits(
    session: AsyncSession, note_id: int, user_id: int
) -> list[NoteLineEdit]:
    await get_note_or_404(session, note_id, user_id)
    result = await session.execute(
        select(NoteLineEdit)
        .where(NoteLineEdit.note_id == note_id, NoteLineEdit.user_id == user_id)
        .order_by(NoteLineEdit.slot_kind, NoteLineEdit.anchor)
    )
    return list(result.scalars().all())


async def edits_for_note_id(session: AsyncSession, note_id: int) -> list[NoteLineEdit]:
    result = await session.execute(
        select(NoteLineEdit)
        .where(NoteLineEdit.note_id == note_id)
        .order_by(NoteLineEdit.slot_kind, NoteLineEdit.anchor)
    )
    return list(result.scalars().all())


async def pending_count(session: AsyncSession, note_id: int) -> int:
    result = await session.execute(
        select(func.count()).select_from(NoteLineEdit).where(NoteLineEdit.note_id == note_id)
    )
    return int(result.scalar_one())


async def pending_counts_for_notes(
    session: AsyncSession, note_ids: list[int]
) -> dict[int, int]:
    if not note_ids:
        return {}
    result = await session.execute(
        select(NoteLineEdit.note_id, func.count())
        .where(NoteLineEdit.note_id.in_(note_ids))
        .group_by(NoteLineEdit.note_id)
    )
    counts = {note_id: int(count) for note_id, count in result.all()}
    return {nid: counts.get(nid, 0) for nid in note_ids}


async def line_edits_for_notes(
    session: AsyncSession, note_ids: list[int]
) -> dict[int, list[NoteLineEdit]]:
    grouped: dict[int, list[NoteLineEdit]] = {nid: [] for nid in note_ids}
    if not note_ids:
        return grouped
    result = await session.execute(
        select(NoteLineEdit)
        .where(NoteLineEdit.note_id.in_(note_ids))
        .order_by(NoteLineEdit.note_id, NoteLineEdit.slot_kind, NoteLineEdit.anchor)
    )
    for edit in result.scalars().all():
        grouped.setdefault(edit.note_id, []).append(edit)
    return grouped


async def clear_line_edits(session: AsyncSession, note_id: int) -> int:
    result = await session.execute(
        delete(NoteLineEdit).where(NoteLineEdit.note_id == note_id)
    )
    return int(result.rowcount or 0)


async def _bump_revision(session: AsyncSession, note: Note) -> Note:
    note.version += 1
    return await flush_note(session, note)


def _current_expected(note: Note, slot_kind: str, anchor: int) -> str | None:
    if slot_kind == LineEditSlot.TITLE:
        return note.title
    lines = split_lines(note.content)
    if slot_kind == LineEditSlot.LINE:
        if 0 <= anchor < len(lines):
            return lines[anchor]
        return None
    if slot_kind == LineEditSlot.INSERT_AFTER:
        if anchor == TITLE_ANCHOR:
            return ""
        if 0 <= anchor < len(lines):
            return lines[anchor]
        return None
    return None


def _edit_is_current(note: Note, edit: NoteLineEdit) -> bool:
    current = _current_expected(note, edit.slot_kind, edit.anchor)
    return current is not None and current == edit.expected


async def drop_stale_line_edits(session: AsyncSession, note: Note) -> int:
    edits = await list_line_edits(session, note.id, note.user_id)
    stale_ids = [e.id for e in edits if not _edit_is_current(note, e)]
    if not stale_ids:
        return 0
    await session.execute(delete(NoteLineEdit).where(NoteLineEdit.id.in_(stale_ids)))
    await session.flush()
    return len(stale_ids)


_TEMP_ANCHOR_BASE = -1_000_000_000


def _shift_pending_anchor_after_accept(
    accepted: NoteLineEdit,
    pending_slot_kind: str,
    pending_anchor: int,
) -> int | None:
    """Adjust a surviving proposal's anchor after one accepted splice, or None to drop it."""
    if accepted.slot_kind == LineEditSlot.TITLE:
        return pending_anchor

    a = accepted.anchor
    if accepted.slot_kind == LineEditSlot.INSERT_AFTER:
        if pending_slot_kind == LineEditSlot.TITLE:
            return pending_anchor
        if a == TITLE_ANCHOR:
            if pending_slot_kind == LineEditSlot.LINE:
                return pending_anchor + 1
            return pending_anchor + 1
        if pending_slot_kind == LineEditSlot.LINE:
            return pending_anchor + 1 if pending_anchor > a else pending_anchor
        if pending_anchor > a:
            return pending_anchor + 1
        return pending_anchor

    if accepted.slot_kind == LineEditSlot.LINE:
        if accepted.op == LineEditOp.DELETE:
            if pending_slot_kind == LineEditSlot.TITLE:
                return pending_anchor
            if pending_anchor == a:
                return None
            if pending_anchor > a:
                return pending_anchor - 1
            return pending_anchor
        if accepted.op == LineEditOp.REPLACE:
            return pending_anchor

    return pending_anchor


async def remap_pending_edits_after_accept(
    session: AsyncSession,
    note: Note,
    accepted: list[NoteLineEdit],
) -> int:
    """Re-anchor surviving proposals after accepted splices that change line indexes."""
    if not accepted:
        return 0
    accepted_ids = {e.id for e in accepted}
    remaining = [
        e
        for e in await list_line_edits(session, note.id, note.user_id)
        if e.id not in accepted_ids
    ]
    if not remaining:
        return 0

    final_anchors: dict[int, int] = {}
    removed_ids: list[int] = []
    for edit in remaining:
        anchor = edit.anchor
        drop = False
        for acc in accepted:
            shifted = _shift_pending_anchor_after_accept(acc, edit.slot_kind, anchor)
            if shifted is None:
                drop = True
                break
            anchor = shifted
        if drop:
            removed_ids.append(edit.id)
        else:
            final_anchors[edit.id] = anchor

    if removed_ids:
        await session.execute(delete(NoteLineEdit).where(NoteLineEdit.id.in_(removed_ids)))

    to_reanchor = [e for e in remaining if e.id in final_anchors and final_anchors[e.id] != e.anchor]
    if not to_reanchor:
        await session.flush()
        return len(removed_ids)

    for edit in to_reanchor:
        edit.anchor = _TEMP_ANCHOR_BASE - edit.id
    await session.flush()
    for edit in to_reanchor:
        edit.anchor = final_anchors[edit.id]
    await session.flush()
    return len(removed_ids)


def _resolve_slot(data: NoteLineEditPropose) -> tuple[str, int, str, str | None]:
    op = data.op
    if data.target == "title":
        if op != "replace":
            raise ValidationError("title edits only support op=replace")
        expected = data.expected
        new_text = data.new_text
        if new_text is None or not new_text.strip():
            raise ValidationError("title replace requires non-empty new_text")
        if "\n" in normalize_newlines(new_text) or "\n" in normalize_newlines(expected):
            raise ValidationError("title must be a single line")
        return LineEditSlot.TITLE, TITLE_ANCHOR, expected, new_text

    if op == "insert_after":
        if data.after_line is None:
            raise ValidationError("insert_after requires after_line (-1 inserts at the start)")
        if data.new_text is None:
            raise ValidationError("insert_after requires new_text")
        new_text = _require_single_line(data.new_text, "new_text")
        expected = _require_single_line(data.expected, "expected")
        return LineEditSlot.INSERT_AFTER, data.after_line, expected, new_text

    if data.line is None:
        raise ValidationError("replace/delete requires line (0-based accepted index)")
    expected = _require_single_line(data.expected, "expected")
    if op == "delete":
        return LineEditSlot.LINE, data.line, expected, None
    if op == "replace":
        if data.new_text is None:
            raise ValidationError("replace requires new_text")
        new_text = _require_single_line(data.new_text, "new_text")
        return LineEditSlot.LINE, data.line, expected, new_text
    raise ValidationError("op must be replace, delete, or insert_after")


def _validate_against_note(note: Note, slot_kind: str, anchor: int, expected: str) -> None:
    current = _current_expected(note, slot_kind, anchor)
    if current is None:
        raise ValidationError(
            "Edit target is out of range for the accepted note. Call read and retry."
        )
    if current != expected:
        raise ValidationError(
            "Stale edit: expected text does not match the accepted note. Call read and retry."
        )


async def propose_line_edit(
    session: AsyncSession,
    note_id: int,
    user_id: int,
    data: NoteLineEditPropose,
) -> tuple[Note, NoteLineEdit]:
    note = await get_note_or_404(session, note_id, user_id)
    slot_kind, anchor, expected, new_text = _resolve_slot(data)
    _validate_against_note(note, slot_kind, anchor, expected)

    result = await session.execute(
        select(NoteLineEdit).where(
            NoteLineEdit.note_id == note_id,
            NoteLineEdit.slot_kind == slot_kind,
            NoteLineEdit.anchor == anchor,
        )
    )
    edit = result.scalar_one_or_none()
    if edit is None:
        edit = NoteLineEdit(
            note_id=note_id,
            user_id=user_id,
            slot_kind=slot_kind,
            anchor=anchor,
            op=data.op if slot_kind != LineEditSlot.TITLE else LineEditOp.REPLACE,
            expected=expected,
            new_text=new_text,
        )
        session.add(edit)
    else:
        edit.op = data.op if slot_kind != LineEditSlot.TITLE else LineEditOp.REPLACE
        edit.expected = expected
        edit.new_text = new_text
    await session.flush()
    await session.refresh(edit)
    note = await _bump_revision(session, note)
    logger.info(
        "Proposed line edit: note_id=%s slot=%s anchor=%s op=%s version=%s",
        note_id,
        slot_kind,
        anchor,
        edit.op,
        note.version,
    )
    return note, edit


def apply_line_edits_to_note(note: Note, edits: list[NoteLineEdit]) -> tuple[str, str]:
    """Return (title, content) after applying the given pending edits."""
    title = note.title
    lines = split_lines(note.content)
    line_ops: dict[int, NoteLineEdit] = {}
    inserts: dict[int, NoteLineEdit] = {}
    for edit in edits:
        if not _edit_is_current(note, edit):
            raise ValidationError(
                "Stale edit: expected text does not match the accepted note. Call read and retry."
            )
        if edit.slot_kind == LineEditSlot.TITLE:
            if not edit.new_text:
                raise ValidationError("title replace requires new_text")
            title = edit.new_text
        elif edit.slot_kind == LineEditSlot.LINE:
            line_ops[edit.anchor] = edit
        elif edit.slot_kind == LineEditSlot.INSERT_AFTER:
            inserts[edit.anchor] = edit

    out: list[str] = []
    if TITLE_ANCHOR in inserts:
        new_text = inserts[TITLE_ANCHOR].new_text
        if new_text is None:
            raise ValidationError("insert_after requires new_text")
        out.append(new_text)
    for i, line in enumerate(lines):
        op = line_ops.get(i)
        if op is None:
            out.append(line)
        elif op.op == LineEditOp.DELETE:
            pass
        elif op.op == LineEditOp.REPLACE:
            if op.new_text is None:
                raise ValidationError("replace requires new_text")
            out.append(op.new_text)
        else:
            raise ValidationError(f"Unsupported line op: {op.op}")
        insert = inserts.get(i)
        if insert is not None:
            if insert.new_text is None:
                raise ValidationError("insert_after requires new_text")
            out.append(insert.new_text)
    return title, join_lines(out)


async def _load_slots(
    session: AsyncSession,
    note_id: int,
    user_id: int,
    slot_kind: str | None,
    anchor: int | None,
) -> list[NoteLineEdit]:
    edits = await list_line_edits(session, note_id, user_id)
    if slot_kind is None and anchor is None:
        return edits
    if slot_kind is None or anchor is None:
        raise ValidationError("slot_kind and anchor must be provided together")
    matched = [e for e in edits if e.slot_kind == slot_kind and e.anchor == anchor]
    if not matched:
        raise NotFoundError("No pending edit for that slot")
    return matched


async def accept_line_edits(
    session: AsyncSession,
    note_id: int,
    user_id: int,
    *,
    slot_kind: str | None = None,
    anchor: int | None = None,
) -> Note:
    note = await get_note_or_404(session, note_id, user_id)
    selected = await _load_slots(session, note_id, user_id, slot_kind, anchor)
    if not selected:
        return note
    title, content = apply_line_edits_to_note(note, selected)
    selected_ids = [e.id for e in selected]
    await session.execute(delete(NoteLineEdit).where(NoteLineEdit.id.in_(selected_ids)))
    note = await update_note(
        session,
        note_id,
        NoteUpdate(title=title, content=content),
    )
    await remap_pending_edits_after_accept(session, note, selected)
    await drop_stale_line_edits(session, note)
    logger.info("Accepted line edits: note_id=%s version=%s", note_id, note.version)
    return note


async def reject_line_edits(
    session: AsyncSession,
    note_id: int,
    user_id: int,
    *,
    slot_kind: str | None = None,
    anchor: int | None = None,
) -> Note:
    note = await get_note_or_404(session, note_id, user_id)
    selected = await _load_slots(session, note_id, user_id, slot_kind, anchor)
    if not selected:
        return note
    selected_ids = [e.id for e in selected]
    await session.execute(delete(NoteLineEdit).where(NoteLineEdit.id.in_(selected_ids)))
    note = await _bump_revision(session, note)
    logger.info("Rejected line edits: note_id=%s version=%s", note_id, note.version)
    return note
