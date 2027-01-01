"""Drop legacy notes, categories, relationships, line edits, and notesearch.

Revision ID: drop_legacy_notes_006
Revises: vault_core_005
Create Date: 2027-01-01
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "drop_legacy_notes_006"
down_revision: Union[str, Sequence[str], None] = "vault_core_005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = (
    "note_line_edits",
    "notesearch",
    "note_categories",
    "relationships",
    "notes",
    "categories",
)


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    for table in _TABLES:
        if table in existing:
            op.drop_table(table)


def downgrade() -> None:
    raise NotImplementedError("legacy note tables are not restored")
