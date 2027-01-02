from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class Space(Base):
    __tablename__ = "spaces"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    last_seq: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class SpaceFile(Base):
    __tablename__ = "space_files"
    __table_args__ = (
        UniqueConstraint("space_id", "path_lower", name="uq_space_files_space_id_path_lower"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    path: Mapped[str] = mapped_column(Text, nullable=False)
    path_lower: Mapped[str] = mapped_column(
        Text,
        Computed("lower(path)", persisted=True),
        nullable=False,
    )
    rev: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    color: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[str] = mapped_column(Text, nullable=False, default="user")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class FileRevision(Base):
    __tablename__ = "file_revisions"

    file_id: Mapped[str] = mapped_column(
        ForeignKey("space_files.id", ondelete="CASCADE"),
        primary_key=True,
    )
    rev: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    parent_rev: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class SyncEvent(Base):
    __tablename__ = "sync_events"
    __table_args__ = (
        UniqueConstraint("space_id", "seq", name="uq_sync_events_space_id_seq"),
        Index("idx_sync_events_space_seq", "space_id", "seq"),
    )

    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[str] = mapped_column(String(26), nullable=False)
    rev: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(16), nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    prev_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class NoteLink(Base):
    __tablename__ = "note_links"
    __table_args__ = (
        Index("idx_note_links_target", "space_id", "target_file_id"),
        Index("idx_note_links_source", "source_file_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_file_id: Mapped[str] = mapped_column(
        ForeignKey("space_files.id", ondelete="CASCADE"),
        nullable=False,
    )
    link_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    raw_target: Mapped[str] = mapped_column(Text, nullable=False)
    target_file_id: Mapped[str | None] = mapped_column(
        ForeignKey("space_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    subpath: Mapped[str | None] = mapped_column(Text, nullable=True)
    alias: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(String(16), nullable=False, default="body")


class NoteRelationship(Base):
    __tablename__ = "note_relationships"
    __table_args__ = (
        UniqueConstraint(
            "space_id",
            "source_file_id",
            "rel_type",
            "raw_target",
            name="uq_note_relationships_source_type_target",
        ),
        Index("idx_note_relationships_target", "space_id", "target_file_id"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_file_id: Mapped[str] = mapped_column(
        ForeignKey("space_files.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_file_id: Mapped[str | None] = mapped_column(
        ForeignKey("space_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    rel_type: Mapped[str] = mapped_column(String(16), nullable=False)
    raw_target: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class NoteTag(Base):
    __tablename__ = "note_tags"
    __table_args__ = (
        Index("idx_note_tags_space_tag", "space_id", "tag_lower"),
    )

    file_id: Mapped[str] = mapped_column(
        ForeignKey("space_files.id", ondelete="CASCADE"),
        primary_key=True,
    )
    tag_lower: Mapped[str] = mapped_column(String(255), primary_key=True)
    origin: Mapped[str] = mapped_column(String(16), primary_key=True)
    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    tag: Mapped[str] = mapped_column(String(255), nullable=False)


class NoteEmbedding(Base):
    __tablename__ = "note_embeddings"
    __table_args__ = (Index("idx_note_embeddings_space", "space_id"),)

    file_id: Mapped[str] = mapped_column(
        ForeignKey("space_files.id", ondelete="CASCADE"),
        primary_key=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    embedding: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class FileSuggestion(Base):
    __tablename__ = "file_suggestions"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id: Mapped[str] = mapped_column(
        ForeignKey("space_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    op: Mapped[str] = mapped_column(String(16), nullable=False)
    line: Mapped[int] = mapped_column(Integer, nullable=False)
    expected: Mapped[str] = mapped_column(Text, nullable=False)
    new_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

