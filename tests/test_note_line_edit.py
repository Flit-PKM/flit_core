"""Pending line-edit splices: propose, stale expected, accept, version bump."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from schemas.note import NoteCreate, NoteUpdate
from schemas.note_line_edit import NoteLineEditPropose
from service.note import create_note, update_note
from models.note_line_edit import LineEditOp, LineEditSlot
from service.note_line_edit import (
    accept_line_edits,
    drop_stale_line_edits,
    list_line_edits,
    propose_line_edit,
    reject_line_edits,
    split_lines,
)
from service.user import create_user
from exceptions import ValidationError


async def _user_and_note(session: AsyncSession, sample_user_data: dict, content: str):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(session, user_data)
    note = await create_note(
        session,
        NoteCreate(title="Edit me", content=content, user_id=user.id),
    )
    await session.commit()
    return user, note


def test_split_lines_preserves_trailing_newline():
    assert split_lines("a\nb") == ["a", "b"]
    assert split_lines("a\n") == ["a", ""]
    assert split_lines("") == []


@pytest.mark.asyncio
async def test_propose_does_not_change_accepted_content(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(
        test_db_session, sample_user_data, "alpha\nbeta"
    )
    version = note.version
    note, edit = await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace",
            line=1,
            expected="beta",
            new_text="gamma",
        ),
    )
    await test_db_session.commit()
    assert note.content == "alpha\nbeta"
    assert note.version == version + 1
    assert edit.new_text == "gamma"
    pending = await list_line_edits(test_db_session, note.id, user.id)
    assert len(pending) == 1


@pytest.mark.asyncio
async def test_stale_expected_is_rejected(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(test_db_session, sample_user_data, "alpha\nbeta")
    with pytest.raises(ValidationError, match="Stale edit"):
        await propose_line_edit(
            test_db_session,
            note.id,
            user.id,
            NoteLineEditPropose(
                op="replace",
                line=1,
                expected="nope",
                new_text="gamma",
            ),
        )


@pytest.mark.asyncio
async def test_accept_replace_and_insert_rebuilds_markdown(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(
        test_db_session, sample_user_data, "alpha\nbeta"
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=0, expected="alpha", new_text="ALPHA"
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="insert_after",
            after_line=1,
            expected="beta",
            new_text="gamma",
        ),
    )
    note = await accept_line_edits(test_db_session, note.id, user.id)
    await test_db_session.commit()
    assert note.content == "ALPHA\nbeta\ngamma"
    assert await list_line_edits(test_db_session, note.id, user.id) == []


@pytest.mark.asyncio
async def test_second_edit_replaces_same_line_slot(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(test_db_session, sample_user_data, "alpha")
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=0, expected="alpha", new_text="one"
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=0, expected="alpha", new_text="two"
        ),
    )
    pending = await list_line_edits(test_db_session, note.id, user.id)
    assert len(pending) == 1
    assert pending[0].new_text == "two"


@pytest.mark.asyncio
async def test_direct_body_edit_drops_stale_proposals_only(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(
        test_db_session, sample_user_data, "line0\nline1\nline2"
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=0, expected="line0", new_text="agent0"
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=2, expected="line2", new_text="agent2"
        ),
    )
    note = await update_note(
        test_db_session,
        note.id,
        NoteUpdate(content="line0-edited\nline1\nline2"),
    )
    await drop_stale_line_edits(test_db_session, note)
    await test_db_session.commit()
    pending = await list_line_edits(test_db_session, note.id, user.id)
    assert len(pending) == 1
    assert pending[0].anchor == 2
    assert pending[0].expected == "line2"


@pytest.mark.asyncio
async def test_partial_accept_insert_after_reanchors_later_proposals(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(
        test_db_session, sample_user_data, "line0\nline1\nline2"
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="insert_after",
            after_line=0,
            expected="line0",
            new_text="inserted",
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=2, expected="line2", new_text="agent2"
        ),
    )
    note = await accept_line_edits(
        test_db_session,
        note.id,
        user.id,
        slot_kind=LineEditSlot.INSERT_AFTER,
        anchor=0,
    )
    await test_db_session.commit()
    assert note.content == "line0\ninserted\nline1\nline2"
    pending = await list_line_edits(test_db_session, note.id, user.id)
    assert len(pending) == 1
    assert pending[0].anchor == 3
    assert pending[0].expected == "line2"


@pytest.mark.asyncio
async def test_partial_accept_delete_reanchors_later_proposals(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(
        test_db_session, sample_user_data, "line0\nline1\nline2"
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(op="delete", line=1, expected="line1"),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=2, expected="line2", new_text="agent2"
        ),
    )
    note = await accept_line_edits(
        test_db_session,
        note.id,
        user.id,
        slot_kind=LineEditSlot.LINE,
        anchor=1,
    )
    await test_db_session.commit()
    assert note.content == "line0\nline2"
    pending = await list_line_edits(test_db_session, note.id, user.id)
    assert len(pending) == 1
    assert pending[0].anchor == 1
    assert pending[0].expected == "line2"


@pytest.mark.asyncio
async def test_partial_accept_replace_keeps_later_line_proposal(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(
        test_db_session, sample_user_data, "line0\nline1\nline2"
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=1, expected="line1", new_text="LINE1"
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=2, expected="line2", new_text="agent2"
        ),
    )
    note = await accept_line_edits(
        test_db_session,
        note.id,
        user.id,
        slot_kind=LineEditSlot.LINE,
        anchor=1,
    )
    await test_db_session.commit()
    assert note.content == "line0\nLINE1\nline2"
    pending = await list_line_edits(test_db_session, note.id, user.id)
    assert len(pending) == 1
    assert pending[0].anchor == 2
    assert pending[0].expected == "line2"


@pytest.mark.asyncio
async def test_reject_bumps_version_without_changing_content(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user, note = await _user_and_note(test_db_session, sample_user_data, "alpha")
    note, _ = await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="delete", line=0, expected="alpha"
        ),
    )
    proposed_version = note.version
    note = await reject_line_edits(test_db_session, note.id, user.id)
    await test_db_session.commit()
    assert note.content == "alpha"
    assert note.version == proposed_version + 1
    assert await list_line_edits(test_db_session, note.id, user.id) == []
