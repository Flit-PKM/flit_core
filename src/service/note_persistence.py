"""Single write path for notes: versions, search index, events."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import ConflictError, ValidationError
from ids import new_id
from models.note import Note
from models.note_version import NoteVersion
from models.notesearch import NoteSearch
from service.events import append_event
from service.note_category import reconcile_tags_to_categories
from service.note_markdown import compose_note_body, extract_search_text, parse_note_body
from service.notesearch import upsert_notesearch


async def get_version_body(
    session: AsyncSession, note_id: str, version: int
) -> str | None:
    row = await session.get(NoteVersion, (note_id, version))
    return row.body if row else None


async def list_note_versions(
    session: AsyncSession, note_id: str
) -> list[NoteVersion]:
    result = await session.execute(
        select(NoteVersion)
        .where(NoteVersion.note_id == note_id)
        .order_by(NoteVersion.version.desc())
    )
    return list(result.scalars().all())


async def save_note_body(
    session: AsyncSession,
    note: Note,
    *,
    body: str,
    actor: str,
    base_version: int | None = None,
    event_type: str = "note.updated",
) -> Note:
    parsed = parse_note_body(body)
    if base_version is not None and note.version != base_version:
        raise ConflictError(
            f"Note version mismatch: expected {base_version}, current {note.version}"
        )

    try:
        previous_status = parse_note_body(note.body).status
    except Exception:
        previous_status = None

    note.body = body
    note.title = parsed.title
    note.version += 1
    note.updated_by = actor

    session.add(
        NoteVersion(
            note_id=note.id,
            version=note.version,
            body=body,
            actor=actor,
        )
    )
    await session.flush()

    title, plain = extract_search_text(body)
    await upsert_notesearch(
        session,
        note.id,
        note.user_id,
        title,
        plain,
    )
    await reconcile_tags_to_categories(session, note.user_id, note.id, parsed.tags)
    await append_event(
        session,
        user_id=note.user_id,
        actor=actor,
        type=event_type,
        note_id=note.id,
        summary={"version": note.version, "title": note.title, "status": parsed.status},
    )
    if previous_status is not None and previous_status != parsed.status:
        await append_event(
            session,
            user_id=note.user_id,
            actor=actor,
            type="note.status_changed",
            note_id=note.id,
            summary={
                "version": note.version,
                "from": previous_status,
                "to": parsed.status,
            },
        )
    await session.refresh(note)
    return note


async def create_note_row(
    session: AsyncSession,
    *,
    user_id: int,
    body: str,
    actor: str,
    source_id: int | None = None,
) -> Note:
    if not body.strip():
        raise ValidationError("Note body is required")
    parse_note_body(body)
    note_id = new_id()
    parsed = parse_note_body(body)
    note = Note(
        id=note_id,
        user_id=user_id,
        title=parsed.title,
        body=body,
        version=1,
        updated_by=actor,
        source_id=source_id,
    )
    session.add(note)
    await session.flush()
    session.add(
        NoteVersion(note_id=note.id, version=1, body=body, actor=actor)
    )
    title, plain = extract_search_text(body)
    await upsert_notesearch(session, note.id, user_id, title, plain)
    await reconcile_tags_to_categories(session, user_id, note.id, parsed.tags)
    await append_event(
        session,
        user_id=user_id,
        actor=actor,
        type="note.created",
        note_id=note.id,
        summary={"version": 1, "title": parsed.title, "status": parsed.status},
    )
    await session.refresh(note)
    return note


async def undo_note(
    session: AsyncSession, note: Note, *, actor: str
) -> Note:
    if note.version <= 1:
        raise ValidationError("Nothing to undo")
    target = note.version - 1
    body = await get_version_body(session, note.id, target)
    if body is None:
        raise ValidationError("Previous version not found")
    try:
        previous_status = parse_note_body(note.body).status
    except Exception:
        previous_status = None
    parsed = parse_note_body(body)
    note.version = target
    note.body = body
    note.title = parsed.title
    note.updated_by = actor
    await session.execute(
        delete(NoteVersion).where(
            NoteVersion.note_id == note.id, NoteVersion.version > target
        )
    )
    await session.flush()
    title, plain = extract_search_text(body)
    await upsert_notesearch(session, note.id, note.user_id, title, plain)
    await reconcile_tags_to_categories(session, note.user_id, note.id, parsed.tags)
    await append_event(
        session,
        user_id=note.user_id,
        actor=actor,
        type="note.updated",
        note_id=note.id,
        summary={"version": note.version, "undo": True, "title": note.title},
    )
    if previous_status is not None and previous_status != parsed.status:
        await append_event(
            session,
            user_id=note.user_id,
            actor=actor,
            type="note.status_changed",
            note_id=note.id,
            summary={
                "version": note.version,
                "from": previous_status,
                "to": parsed.status,
                "undo": True,
            },
        )
    await session.refresh(note)
    return note


async def set_note_tags(
    session: AsyncSession, note: Note, tags: list[str], *, actor: str = "user"
) -> Note:
    from service.note_markdown import replace_note_tags

    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        name = raw.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        cleaned.append(name)
    if parse_note_body(note.body).tags == cleaned:
        return note
    return await save_note_body(
        session, note, body=replace_note_tags(note.body, cleaned), actor=actor
    )


async def hard_delete_note_search(session: AsyncSession, note_id: str) -> None:
    await session.execute(delete(NoteSearch).where(NoteSearch.note_id == note_id))