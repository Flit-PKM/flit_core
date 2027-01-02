"""Add note_embeddings for hybrid search.

Revision ID: note_embeddings_011
Revises: spaces_rename_010
Create Date: 2027-01-02
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "note_embeddings_011"
down_revision: Union[str, Sequence[str], None] = "spaces_rename_010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "note_embeddings" in tables or "space_files" not in tables:
        return
    op.create_table(
        "note_embeddings",
        sa.Column("file_id", sa.String(26), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("space_id", sa.String(26), nullable=False),
        sa.Column("embedding", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["space_files.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id", "ordinal"),
    )
    op.create_index("idx_note_embeddings_space", "note_embeddings", ["space_id"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "note_embeddings" not in tables:
        return
    op.drop_index("idx_note_embeddings_space", table_name="note_embeddings")
    op.drop_table("note_embeddings")
