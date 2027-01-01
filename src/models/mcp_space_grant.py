from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class McpSpaceGrant(Base):
    __tablename__ = "mcp_space_grants"
    __table_args__ = (
        UniqueConstraint(
            "auth_method",
            "credential_id",
            "space_id",
            name="uq_mcp_space_grants_agent_space",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    auth_method: Mapped[str] = mapped_column(String(16), nullable=False)
    credential_id: Mapped[int] = mapped_column(Integer, nullable=False)
    space_id: Mapped[str] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
