"""Tests for RBAC (S3.7)."""

from __future__ import annotations

import pytest

from src.models.message import InboundMessage
from src.security.rbac import (
    ROLE_PERMISSIONS,
    AccessControl,
    PermissionDenied,
    Role,
    UserDirectory,
    permission_table,
)


def test_default_role_is_user_least_privilege():
    ac = AccessControl()
    assert ac.directory.role_of("nobody") == Role.USER
    ac.authorize("nobody", "chat")
    ac.authorize("nobody", "reminder.create")
    with pytest.raises(PermissionDenied) as exc:
        ac.authorize("nobody", "config.write")
    assert "config.write" in str(exc.value)


def test_owner_can_everything_admin_split():
    directory = UserDirectory()
    directory.set_role("boss", Role.OWNER)
    directory.set_role("ops", Role.ADMIN)
    ac = AccessControl(directory)

    ac.authorize("boss", "config.write")
    ac.authorize("ops", "config.read")
    ac.authorize("ops", "reminder.manage_all")
    with pytest.raises(PermissionDenied):
        ac.authorize("ops", "config.write")
    with pytest.raises(PermissionDenied):
        ac.authorize("boss", "nonexistent.perm")  # unknown permission denied


def test_extra_grant_extends_role():
    directory = UserDirectory()
    directory.grant("u1", "config.read")  # user normally cannot read config
    ac = AccessControl(directory)
    ac.authorize("u1", "config.read")
    with pytest.raises(PermissionDenied):
        ac.authorize("u1", "config.write")  # only the granted one


def test_grant_unknown_permission_rejected():
    directory = UserDirectory()
    with pytest.raises(ValueError):
        directory.grant("u1", "made.up")


@pytest.mark.asyncio
async def test_require_decorator_with_inbound_message():
    ac = AccessControl()
    directory = UserDirectory()
    directory.set_role("admin1", Role.ADMIN)
    ac.directory = directory

    @ac.require("reminder.manage_all")
    async def handler(msg: InboundMessage) -> str:
        return "ok"

    admin_msg = InboundMessage.from_text("x")
    admin_msg.sender = "admin1"
    assert await handler(admin_msg) == "ok"

    plain_msg = InboundMessage.from_text("x")
    plain_msg.sender = "someone"
    with pytest.raises(PermissionDenied):
        await handler(plain_msg)


def test_permission_table_shape():
    table = permission_table()
    assert table["config.write"] == ["owner"]
    assert set(table["chat"]) == {"owner", "admin", "user"}
    # every role's set is consistent with the table
    for perm, roles in table.items():
        for role_name in roles:
            assert perm in ROLE_PERMISSIONS[Role(role_name)]
