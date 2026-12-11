"""Changing a setting writes an audit row, so audit subscribers hear about it."""

from sqlalchemy import select

from app.models.audit_log import AuditLog


async def _rows(db):
    q = select(AuditLog).where(AuditLog.action == "setting_updated").order_by(AuditLog.id)
    return (await db.execute(q)).scalars().all()


async def test_a_change_is_audited_with_old_and_new_value(superuser_client, db):
    r = await superuser_client.patch("/api/settings/ssh.connect_timeout", json={"value": "25"})
    assert r.status_code == 200, r.text
    (row,) = await _rows(db)
    assert row.entity_type == "setting"
    assert row.user_id is not None
    assert row.before_state == {"key": "ssh.connect_timeout", "value": "10"}
    assert row.after_state == {"key": "ssh.connect_timeout", "value": "25"}

    r = await superuser_client.patch("/api/settings/ssh.connect_timeout", json={"value": "30"})
    assert r.status_code == 200
    assert (await _rows(db))[-1].before_state["value"] == "25"


async def test_saving_the_same_value_writes_nothing(superuser_client, db):
    await superuser_client.patch("/api/settings/ssh.connect_timeout", json={"value": "25"})
    await superuser_client.patch("/api/settings/ssh.connect_timeout", json={"value": "25"})
    assert len(await _rows(db)) == 1


async def test_a_refused_value_writes_nothing(superuser_client, db):
    r = await superuser_client.patch("/api/settings/ssh.connect_timeout", json={"value": "-4"})
    assert r.status_code == 422
    assert await _rows(db) == []
