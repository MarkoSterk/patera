from __future__ import annotations

import asyncio
from typing import Any, Optional

from patera.auth import AuthUtils
from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..errors import Conflict, ExamError, require
from ..schemas import Role, UserIn
from .base import Base

INSTRUCTOR = "INSTRUCTOR"
ADMIN = "ADMIN"


class User(Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    is_instructor: Mapped[bool] = mapped_column(Boolean, default=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0)

    class Meta(Base.Meta):
        exclude_from_create_form = ["id", "password_hash", "token_version"]
        exclude_from_update_form = ["password_hash", "token_version"]
        exclude_from_table = ["password_hash"]
        add_to_form = {"password": str}
        custom_labels = {
            "password": "New password (12+ characters; blank keeps current)",
            "token_version": "Token version (increase to sign the user out)",
        }

    @property
    def roles(self) -> list[str]:
        return [
            role
            for role, enabled in (
                (INSTRUCTOR, self.is_instructor),
                (ADMIN, self.is_admin),
            )
            if enabled
        ]

    @staticmethod
    async def hash_password(password: str) -> str:
        return await asyncio.to_thread(AuthUtils.create_password_hash, password)

    @classmethod
    async def ensure_email_free(cls, email: str, user_id: Optional[str] = None) -> None:
        """No other user has this email address."""
        existing = await cls.query().filter_by(email=email).first()
        require(
            existing is None or existing.id == user_id, "Email already exists", Conflict
        )

    async def ensure_admin_remains(self) -> None:
        """Removing this user, or their admin role, leaves another admin."""
        if self.is_admin:
            admins = await User.query().filter_by(is_admin=True).count()
            require(admins > 1, "Keep at least one admin", Conflict)

    async def admin_clean(
        self, values: dict[str, Any], creating: bool
    ) -> dict[str, Any]:
        roles: list[Role] = []
        if values.get("is_instructor"):
            roles.append("INSTRUCTOR")
        if values.get("is_admin"):
            roles.append("ADMIN")
        data = UserIn(
            email=values.get("email") or "",
            password=values.pop("password", None),
            roles=roles,
        )
        if creating and not data.password:
            raise ExamError("Use a password of at least 12 characters")
        await User.ensure_email_free(data.email, None if creating else self.id)
        if not creating and ADMIN not in data.roles:
            await self.ensure_admin_remains()
        values.update(
            email=data.email,
            is_instructor=INSTRUCTOR in data.roles,
            is_admin=ADMIN in data.roles,
        )
        if data.password:
            values["password_hash"] = await User.hash_password(data.password)
            if not creating:
                values["token_version"] = (self.token_version or 0) + 1
        return values

    async def admin_check_delete(self) -> None:
        await self.ensure_admin_remains()
