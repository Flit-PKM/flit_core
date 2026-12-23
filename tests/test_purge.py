"""Tests for purge: soft-deleted graph rows older than N weeks are hard-deleted."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from ids import new_id
from models.category import Category
from models.user import User
from service.purge import purge_soft_deleted_older_than


@pytest_asyncio.fixture
async def purge_test_data(test_db_session: AsyncSession):
    user = User(
        username="purgeuser",
        email="purge@example.com",
        password_hash=get_password_hash("password123"),
        is_active=True,
        is_verified=False,
    )
    test_db_session.add(user)
    await test_db_session.flush()
    await test_db_session.commit()
    return {"user": user}


@pytest.mark.asyncio
async def test_purge_removes_old_soft_deleted_category(
    test_db_session: AsyncSession,
    purge_test_data: dict,
):
    user = purge_test_data["user"]
    cat = Category(id=new_id(), user_id=user.id, name="Old", is_deleted=True)
    test_db_session.add(cat)
    await test_db_session.flush()
    cat_id = cat.id
    await test_db_session.commit()

    eight_weeks_ago = (datetime.now(timezone.utc) - timedelta(weeks=8)).replace(
        tzinfo=None
    )
    cat.updated_at = eight_weeks_ago
    await test_db_session.flush()
    await test_db_session.commit()

    counts = await purge_soft_deleted_older_than(test_db_session, weeks=6)
    assert counts.get("categories", 0) >= 1

    test_db_session.expire_all()
    row = await test_db_session.get(Category, cat_id)
    assert row is None


@pytest.mark.asyncio
async def test_purge_leaves_recent_soft_deleted(
    test_db_session: AsyncSession,
    purge_test_data: dict,
):
    user = purge_test_data["user"]
    cat = Category(id=new_id(), user_id=user.id, name="Recent", is_deleted=True)
    test_db_session.add(cat)
    await test_db_session.commit()

    counts = await purge_soft_deleted_older_than(test_db_session, weeks=6)
    assert counts.get("categories", 0) == 0
    assert await test_db_session.get(Category, cat.id) is not None


@pytest.mark.asyncio
async def test_purge_leaves_non_deleted(
    test_db_session: AsyncSession,
    purge_test_data: dict,
):
    user = purge_test_data["user"]
    cat = Category(id=new_id(), user_id=user.id, name="Active", is_deleted=False)
    test_db_session.add(cat)
    await test_db_session.commit()

    eight_weeks_ago = (datetime.now(timezone.utc) - timedelta(weeks=8)).isoformat()
    await test_db_session.execute(
        text("UPDATE categories SET updated_at = :t WHERE id = :id"),
        {"t": eight_weeks_ago, "id": cat.id},
    )
    await test_db_session.commit()

    counts = await purge_soft_deleted_older_than(test_db_session, weeks=6)
    assert counts.get("categories", 0) == 0