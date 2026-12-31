"""Add note_line_edits for pending per-line note proposals.

Revision ID: add_note_line_edits_004
Revises: add_email_templates_003
Create Date: 2026-12-24
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_note_line_edits_004"
down_revision: Union[str, Sequence[str], None] = "add_email_templates_003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "note_line_edits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("note_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("slot_kind", sa.String(length=20), nullable=False),
        sa.Column("anchor", sa.Integer(), nullable=False),
        sa.Column("op", sa.String(length=20), nullable=False),
        sa.Column("expected", sa.Text(), nullable=False),
        sa.Column("new_text", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["note_id"],
            ["notes.id"],
            name="fk_note_line_edits_note_id_notes",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_note_line_edits_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_note_line_edits"),
        sa.UniqueConstraint(
            "note_id",
            "slot_kind",
            "anchor",
            name="uq_note_line_edits_note_id_slot_kind_anchor",
        ),
    )
    op.create_index("ix_note_line_edits_note_id", "note_line_edits", ["note_id"])
    op.create_index("ix_note_line_edits_user_id", "note_line_edits", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_note_line_edits_user_id", table_name="note_line_edits")
    op.drop_index("ix_note_line_edits_note_id", table_name="note_line_edits")
    op.drop_table("note_line_edits")
