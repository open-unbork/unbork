"""Creating, editing and deleting a host is audited (C-065).

One row per successful call, naming the user, with only the changed
fields for an edit and nothing that could be a secret.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.audit import register_audit_subscriber, reset_audit_subscribers
from app.models.audit_log import AuditLog
from tests.conftest import create_group, create_host, create_ssh_key

pytestmark = pytest.mark.integration

_SECRETISH = ("secret", "password", "private", "token", "key_material", "encrypted")


async def _rows(db, action: str, host_id: int) -> list[AuditLog]:
    return list(
        (
            await db.execute(
                select(AuditLog)
                .where(AuditLog.action == action, AuditLog.entity_id == host_id)
                .order_by(AuditLog.id)
            )
        )
        .scalars()
        .all()
    )


def _assert_no_secrets(state: dict | None) -> None:
    for key in state or {}:
        assert not any(word in key.lower() for word in _SECRETISH), key


@pytest.fixture
def received():
    reset_audit_subscribers()
    entries: list = []
    register_audit_subscriber(entries.append)
    yield entries
    reset_audit_subscribers()


async def test_create_writes_one_row_with_the_new_state(superuser_client, db, received):
    key = await create_ssh_key(db)
    group = await create_group(db)
    await db.commit()

    resp = await superuser_client.post(
        "/api/hosts",
        json={
            "hostname": "audited-host",
            "ip_address": "10.9.0.1",
            "ssh_key_id": key.id,
            "group_ids": [group.id],
        },
    )
    assert resp.status_code == 201, resp.text
    host_id = resp.json()["id"]

    rows = await _rows(db, "host_created", host_id)
    assert len(rows) == 1
    row = rows[0]
    assert row.entity_type == "host"
    assert row.user_id is not None
    assert row.before_state is None
    assert row.after_state["hostname"] == "audited-host"
    assert row.after_state["ip_address"] == "10.9.0.1"
    assert row.after_state["group_ids"] == [group.id]
    _assert_no_secrets(row.after_state)
    assert any(e.action == "host_created" and e.entity_id == host_id for e in received)


async def test_an_edit_writes_only_the_changed_fields(superuser_client, db):
    host = await create_host(db, hostname="edit-me", ip="10.9.0.2")
    await db.commit()

    resp = await superuser_client.put(
        f"/api/hosts/{host.id}", json={"ssh_port": 2222, "ip_address": "10.9.0.2"}
    )
    assert resp.status_code == 200, resp.text

    rows = await _rows(db, "host_updated", host.id)
    assert len(rows) == 1
    assert rows[0].before_state == {"hostname": "edit-me", "ssh_port": 22}
    assert rows[0].after_state == {"hostname": "edit-me", "ssh_port": 2222}


async def test_a_group_change_is_recorded(superuser_client, db):
    group = await create_group(db)
    host = await create_host(db, hostname="joins-a-group")
    await db.commit()

    resp = await superuser_client.put(f"/api/hosts/{host.id}", json={"group_ids": [group.id]})
    assert resp.status_code == 200, resp.text

    rows = await _rows(db, "host_updated", host.id)
    assert len(rows) == 1
    assert rows[0].before_state["group_ids"] == []
    assert rows[0].after_state["group_ids"] == [group.id]


async def test_an_edit_that_changes_nothing_writes_no_row(superuser_client, db):
    host = await create_host(db, hostname="unchanged", ip="10.9.0.3")
    await db.commit()

    resp = await superuser_client.put(
        f"/api/hosts/{host.id}", json={"hostname": "unchanged", "ip_address": "10.9.0.3"}
    )
    assert resp.status_code == 200, resp.text
    assert await _rows(db, "host_updated", host.id) == []


async def test_a_refused_edit_writes_no_row(regular_user_client, db):
    """The operator role has config.edit; a 404 is the refused case here."""
    resp = await regular_user_client.put("/api/hosts/999999", json={"ssh_port": 2200})
    assert resp.status_code == 404
    assert await _rows(db, "host_updated", 999999) == []


async def test_delete_writes_one_row_with_the_old_state(superuser_client, db):
    host = await create_host(db, hostname="delete-me", ip="10.9.0.4")
    await db.commit()
    host_id = host.id

    resp = await superuser_client.delete(f"/api/hosts/{host_id}")
    assert resp.status_code == 204, resp.text

    rows = await _rows(db, "host_deleted", host_id)
    assert len(rows) == 1
    assert rows[0].after_state is None
    assert rows[0].before_state["hostname"] == "delete-me"
    assert rows[0].before_state["ip_address"] == "10.9.0.4"
    _assert_no_secrets(rows[0].before_state)


async def test_a_delete_refused_for_dependents_writes_no_row(superuser_client, db, monkeypatch):
    from app.hosts import dependents

    host = await create_host(db, hostname="has-dependents")
    await db.commit()

    async def _deps(_db, _host_id):
        return dependents.HostDependents(rule_ids=[1], hosts_entry_ids=[])

    monkeypatch.setattr(dependents, "get_host_dependents", _deps)
    resp = await superuser_client.delete(f"/api/hosts/{host.id}")
    assert resp.status_code == 409
    assert await _rows(db, "host_deleted", host.id) == []
