"""Role-based access control (M13/S3.7).

Model:
  * Three roles — `owner` (instance owner, everything), `admin` (session
    management and reminders for others), `user` (chat + own data).
  * Every privileged action is a named permission; roles map to permission
    sets, and per-user grants can extend them.
  * Checks are explicit (`authorize()` / `require()`), so adapters and routes
    call them at the boundary — no hidden magic.

The permission table covers the control-plane actions that actually exist in
this codebase today (config, reminders, users, session lifecycle, content).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable

from src.models.message import InboundMessage


class Role(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    USER = "user"


PERMISSIONS: dict[str, frozenset[Role]] = {
    "chat": frozenset({Role.OWNER, Role.ADMIN, Role.USER}),
    "config.read": frozenset({Role.OWNER, Role.ADMIN}),
    "config.write": frozenset({Role.OWNER}),
    "reminder.create": frozenset({Role.OWNER, Role.ADMIN, Role.USER}),
    "reminder.manage_all": frozenset({Role.OWNER, Role.ADMIN}),
    "content.generate": frozenset({Role.OWNER, Role.ADMIN, Role.USER}),
    "session.stop": frozenset({Role.OWNER, Role.ADMIN, Role.USER}),
    "session.stop_all": frozenset({Role.OWNER, Role.ADMIN}),
    "user.manage": frozenset({Role.OWNER}),
    "audit.read": frozenset({Role.OWNER, Role.ADMIN}),  # crisis events included
}

ROLE_PERMISSIONS: dict[Role, set[str]] = {
    role: {perm for perm, roles in PERMISSIONS.items() if role in roles}
    for role in Role
}


class PermissionDenied(Exception):
    """Raised when a user lacks the required permission; message is safe to
    show back to the caller (no internals leaked)."""

    def __init__(self, user_id: str, permission: str) -> None:
        self.user_id = user_id
        self.permission = permission
        super().__init__(f"权限不足：用户 {user_id} 无权执行 {permission}")


@dataclass
class UserDirectory:
    """user_id -> role, plus per-user extra grants."""

    roles: dict[str, Role] = field(default_factory=dict)
    grants: dict[str, set[str]] = field(default_factory=dict)

    def role_of(self, user_id: str) -> Role:
        return self.roles.get(user_id, Role.USER)  # default: least privilege

    def can(self, user_id: str, permission: str) -> bool:
        if permission in self.grants.get(user_id, set()):
            return True
        return permission in ROLE_PERMISSIONS[self.role_of(user_id)]

    def set_role(self, user_id: str, role: Role) -> None:
        self.roles[user_id] = role

    def grant(self, user_id: str, permission: str) -> None:
        if permission not in PERMISSIONS:
            raise ValueError(f"unknown permission: {permission}")
        self.grants.setdefault(user_id, set()).add(permission)


class AccessControl:
    def __init__(self, directory: UserDirectory | None = None) -> None:
        self.directory = directory or UserDirectory()

    def authorize(self, user_id: str, permission: str) -> None:
        if not self.directory.can(user_id, permission):
            raise PermissionDenied(user_id, permission)

    def require(self, permission: str):
        """Decorator for async handlers whose first arg carries `sender` or
        an InboundMessage (its `sender` field is used as the user id)."""

        def wrapper(fn: Callable[..., Awaitable]):
            async def inner(*args, **kwargs):
                user_id = _extract_user(args, kwargs)
                self.authorize(user_id, permission)
                return await fn(*args, **kwargs)

            return inner

        return wrapper


def _extract_user(args: tuple, kwargs: dict) -> str:
    for value in (*args, *kwargs.values()):
        if isinstance(value, InboundMessage):
            return value.sender
        if isinstance(value, str) and value:
            return value
    return ""


def permission_table() -> dict[str, list[str]]:
    """For the console: permission -> role names allowed."""
    return {perm: sorted(r.value for r in roles) for perm, roles in PERMISSIONS.items()}
