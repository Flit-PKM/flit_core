"""Add file_suggestions for pending vault line edits.

Revision ID: file_suggestions_007
Revises: drop_legacy_notes_006
Create Date: 2027-01-01
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "file_suggestions_007"
down_revision: Union[str, Sequence[str], None] = "drop_legacy_notes_006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if "file_suggestions" in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        "file_suggestions",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("vault_id", sa.String(length=26), nullable=False),
        sa.Column("file_id", sa.String(length=26), nullable=False),
        sa.Column("op", sa.String(length=16), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
        sa.Column("expected", sa.Text(), nullable=False),
        sa.Column("new_text", sa.Text(), nullable=True),
        sa.Column("base_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"], ["vaults.id"], name="fk_file_suggestions_vault_id_vaults", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["vault_files.id"],
            name="fk_file_suggestions_file_id_vault_files",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_file_suggestions"),
    )
    op.create_index("ix_file_suggestions_vault_id", "file_suggestions", ["vault_id"])
    op.create_index("ix_file_suggestions_file_id", "file_suggestions", ["file_id"])


def downgrade() -> None:
    op.drop_index("ix_file_suggestions_file_id", table_name="file_suggestions")
    op.drop_index("ix_file_suggestions_vault_id", table_name="file_suggestions")
    op.drop_table("file_suggestions")
