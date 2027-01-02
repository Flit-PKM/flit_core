"""Add vault storage tables for Markdown notes.

Revision ID: vault_core_005
Revises: add_note_line_edits_004
Create Date: 2027-01-01
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "vault_core_005"
down_revision: Union[str, Sequence[str], None] = "add_note_line_edits_004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # baseline_001 uses live metadata.create_all, so a fresh DB may already
    # have these tables by the time this revision runs.
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "vaults" in existing or "spaces" in existing:
        return

    op.create_table(
        "vaults",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("last_seq", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_vaults_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_vaults"),
    )
    op.create_index("ix_vaults_user_id", "vaults", ["user_id"])

    op.create_table(
        "vault_files",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("vault_id", sa.String(length=26), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column(
            "path_lower",
            sa.Text(),
            sa.Computed("lower(path)", persisted=True),
            nullable=False,
        ),
        sa.Column("rev", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("raw_bytes", sa.LargeBinary(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=False, server_default="user"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"],
            ["vaults.id"],
            name="fk_vault_files_vault_id_vaults",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_vault_files"),
        sa.UniqueConstraint(
            "vault_id", "path_lower", name="uq_vault_files_vault_id_path_lower"
        ),
    )
    op.create_index("ix_vault_files_vault_id", "vault_files", ["vault_id"])

    op.create_table(
        "file_revisions",
        sa.Column("file_id", sa.String(length=26), nullable=False),
        sa.Column("rev", sa.BigInteger(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("raw_bytes", sa.LargeBinary(), nullable=False),
        sa.Column("parent_rev", sa.BigInteger(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["vault_files.id"],
            name="fk_file_revisions_file_id_vault_files",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("file_id", "rev", name="pk_file_revisions"),
    )

    op.create_table(
        "sync_events",
        sa.Column("vault_id", sa.String(length=26), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("file_id", sa.String(length=26), nullable=False),
        sa.Column("rev", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("prev_path", sa.Text(), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"],
            ["vaults.id"],
            name="fk_sync_events_vault_id_vaults",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("vault_id", "seq", name="pk_sync_events"),
        sa.UniqueConstraint("vault_id", "seq", name="uq_sync_events_vault_id_seq"),
    )
    op.create_index("idx_sync_events_vault_seq", "sync_events", ["vault_id", "seq"])

    op.create_table(
        "note_links",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("vault_id", sa.String(length=26), nullable=False),
        sa.Column("source_file_id", sa.String(length=26), nullable=False),
        sa.Column("link_kind", sa.String(length=16), nullable=False),
        sa.Column("raw_target", sa.Text(), nullable=False),
        sa.Column("target_file_id", sa.String(length=26), nullable=True),
        sa.Column("subpath", sa.Text(), nullable=True),
        sa.Column("alias", sa.Text(), nullable=True),
        sa.Column("origin", sa.String(length=16), nullable=False, server_default="body"),
        sa.ForeignKeyConstraint(
            ["vault_id"],
            ["vaults.id"],
            name="fk_note_links_vault_id_vaults",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_file_id"],
            ["vault_files.id"],
            name="fk_note_links_source_file_id_vault_files",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_file_id"],
            ["vault_files.id"],
            name="fk_note_links_target_file_id_vault_files",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_note_links"),
    )
    op.create_index("idx_note_links_target", "note_links", ["vault_id", "target_file_id"])
    op.create_index("idx_note_links_source", "note_links", ["source_file_id"])

    op.create_table(
        "note_relationships",
        sa.Column("id", sa.String(length=26), nullable=False),
        sa.Column("vault_id", sa.String(length=26), nullable=False),
        sa.Column("source_file_id", sa.String(length=26), nullable=False),
        sa.Column("target_file_id", sa.String(length=26), nullable=True),
        sa.Column("rel_type", sa.String(length=16), nullable=False),
        sa.Column("raw_target", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"],
            ["vaults.id"],
            name="fk_note_relationships_vault_id_vaults",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_file_id"],
            ["vault_files.id"],
            name="fk_note_relationships_source_file_id_vault_files",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_file_id"],
            ["vault_files.id"],
            name="fk_note_relationships_target_file_id_vault_files",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_note_relationships"),
        sa.UniqueConstraint(
            "vault_id",
            "source_file_id",
            "rel_type",
            "raw_target",
            name="uq_note_relationships_source_type_target",
        ),
    )
    op.create_index(
        "idx_note_relationships_target",
        "note_relationships",
        ["vault_id", "target_file_id"],
    )

    op.create_table(
        "note_tags",
        sa.Column("file_id", sa.String(length=26), nullable=False),
        sa.Column("tag_lower", sa.String(length=255), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("vault_id", sa.String(length=26), nullable=False),
        sa.Column("tag", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["vault_files.id"],
            name="fk_note_tags_file_id_vault_files",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["vault_id"],
            ["vaults.id"],
            name="fk_note_tags_vault_id_vaults",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("file_id", "tag_lower", "origin", name="pk_note_tags"),
    )
    op.create_index("idx_note_tags_vault_tag", "note_tags", ["vault_id", "tag_lower"])


def downgrade() -> None:
    op.drop_index("idx_note_tags_vault_tag", table_name="note_tags")
    op.drop_table("note_tags")
    op.drop_index("idx_note_relationships_target", table_name="note_relationships")
    op.drop_table("note_relationships")
    op.drop_index("idx_note_links_source", table_name="note_links")
    op.drop_index("idx_note_links_target", table_name="note_links")
    op.drop_table("note_links")
    op.drop_index("idx_sync_events_vault_seq", table_name="sync_events")
    op.drop_table("sync_events")
    op.drop_table("file_revisions")
    op.drop_index("ix_vault_files_vault_id", table_name="vault_files")
    op.drop_table("vault_files")
    op.drop_index("ix_vaults_user_id", table_name="vaults")
    op.drop_table("vaults")
