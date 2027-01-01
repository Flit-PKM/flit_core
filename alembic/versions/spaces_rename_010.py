"""Rename vault tables to spaces and add MCP space grants.

Revision ID: spaces_rename_010
Revises: vault_files_color_009
Create Date: 2027-01-01
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "spaces_rename_010"
down_revision: Union[str, Sequence[str], None] = "vault_files_color_009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMN_TABLES = (
    "space_files",
    "sync_events",
    "note_links",
    "note_relationships",
    "note_tags",
    "file_suggestions",
)


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "vaults" in tables:
        op.rename_table("vaults", "spaces")
        op.rename_table("vault_files", "space_files")
        for table in _COLUMN_TABLES:
            with op.batch_alter_table(table) as batch:
                batch.alter_column("vault_id", new_column_name="space_id")

    tables = set(sa.inspect(bind).get_table_names())
    if "mcp_space_grants" not in tables:
        op.create_table(
            "mcp_space_grants",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("auth_method", sa.String(length=16), nullable=False),
            sa.Column("credential_id", sa.Integer(), nullable=False),
            sa.Column("space_id", sa.String(length=26), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "auth_method",
                "credential_id",
                "space_id",
                name="uq_mcp_space_grants_agent_space",
            ),
        )
        op.create_index("ix_mcp_space_grants_user_id", "mcp_space_grants", ["user_id"])
        op.create_index("ix_mcp_space_grants_space_id", "mcp_space_grants", ["space_id"])

    _backfill_default_grants(bind)


def _backfill_default_grants(bind) -> None:
    users = bind.execute(
        sa.text(
            """
            SELECT user_id FROM mcp_api_keys WHERE revoked_at IS NULL
            UNION
            SELECT user_id FROM mcp_refresh_tokens WHERE revoked_at IS NULL
            """
        )
    ).fetchall()
    for (user_id,) in users:
        space = bind.execute(
            sa.text(
                "SELECT id FROM spaces WHERE user_id = :user_id ORDER BY created_at, id LIMIT 1"
            ),
            {"user_id": user_id},
        ).fetchone()
        if space is None:
            continue
        space_id = space[0]
        for method, table in (("mcp_api_key", "mcp_api_keys"), ("mcp_oauth", "mcp_refresh_tokens")):
            rows = bind.execute(
                sa.text(f"SELECT id FROM {table} WHERE user_id = :user_id AND revoked_at IS NULL"),
                {"user_id": user_id},
            ).fetchall()
            for (credential_id,) in rows:
                exists = bind.execute(
                    sa.text(
                        """
                        SELECT 1 FROM mcp_space_grants
                        WHERE auth_method = :method AND credential_id = :credential_id
                          AND space_id = :space_id
                        """
                    ),
                    {
                        "method": method,
                        "credential_id": credential_id,
                        "space_id": space_id,
                    },
                ).fetchone()
                if exists:
                    continue
                bind.execute(
                    sa.text(
                        """
                        INSERT INTO mcp_space_grants
                            (user_id, auth_method, credential_id, space_id)
                        VALUES (:user_id, :method, :credential_id, :space_id)
                        """
                    ),
                    {
                        "user_id": user_id,
                        "method": method,
                        "credential_id": credential_id,
                        "space_id": space_id,
                    },
                )


def downgrade() -> None:
    op.drop_index("ix_mcp_space_grants_space_id", table_name="mcp_space_grants")
    op.drop_index("ix_mcp_space_grants_user_id", table_name="mcp_space_grants")
    op.drop_table("mcp_space_grants")
    for table in _COLUMN_TABLES:
        with op.batch_alter_table(table) as batch:
            batch.alter_column("space_id", new_column_name="vault_id")
    op.rename_table("space_files", "vault_files")
    op.rename_table("spaces", "vaults")
