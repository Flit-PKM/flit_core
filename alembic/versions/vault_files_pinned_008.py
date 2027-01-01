"""Add vault_files.pinned.

Revision ID: vault_files_pinned_008
Revises: file_suggestions_007
Create Date: 2027-01-01
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "vault_files_pinned_008"
down_revision: Union[str, Sequence[str], None] = "file_suggestions_007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "vault_files" not in tables:
        return
    columns = {col["name"] for col in sa.inspect(bind).get_columns("vault_files")}
    if "pinned" in columns:
        return
    op.add_column(
        "vault_files",
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("vault_files", "pinned")
