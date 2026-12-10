# ruff: noqa: F811 - the fixtures imported from tests.action_fixtures are requested by name
"""Per-host action envelope tests — snapshot / verify / rollback toggles.

Covers the run-time toggles ``snapshot_enabled``, ``verify_enabled``,
``auto_rollback`` on :class:`app.models.action_run.ActionRun` and
verifies the per-host executor (``app.tasks.action_host``) honours
each one in the same way the group-dispatch path
(``app.tasks.action_group``) already does:

* ``snapshot_enabled=False``  → no pre-action snapshot is taken (Phase A
  is skipped, no Proxmox client loaded, no snapshot row recorded).
* ``verify_enabled=False``    → no post-action verify runs (Phase D is
  skipped, even when the playbook took a snapshot).
* ``auto_rollback=False``     → the snapshot is left in place on failure
  (Phase E is skipped, ``rollback_to_snapshot`` is not called).

Lock-plumbing tests (claim-or-defer, dispatch-next-pending) live in
``test_action_host_locking.py``.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select

from app.models.action_run import ActionHostRun, ActionRun
from tests.action_fixtures import (  # noqa: F401 - fixtures used by name
    _FakeProxmoxClient,
    _FakeRedis,
    _make_destructive_run,
    _make_simple_run,
    _runner,
    _seed_proxmox_node,
    _seed_vm_mapping,
    bypass_preflight,
    fake_proxmox,
    fake_redis,
    fake_verify_pass,
    patch_task_session,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sample_pack")]


async def test_snapshot_enabled_false_skips_snapshot_phase(
    db, fake_redis, fake_proxmox, fake_verify_pass
):
    """``snapshot_enabled=False`` → no pre-action snapshot taken, no
    Proxmox snapshot row recorded on the per-host run. The rollback
    helper is also implicitly disabled (no snapshot to revert to)."""
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id, _, _ = await _make_destructive_run(db, snapshot_enabled=False)

    runner = _runner(status="successful", rc=0)
    with patch("app.ansible_runtime.runner.run_ansible", return_value=runner):
        await _run_action_host_async(run_id, hr_id)

    # No snapshots taken.
    assert fake_proxmox.created == []
    assert fake_proxmox.rolled_back == []
    assert fake_proxmox.deleted == []

    # ActionHostRun has no snapshot_name recorded.
    hr = (await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr_id))).scalar_one()
    assert hr.snapshot_name is None
    assert hr.status == "succeeded"


# ---------------------------------------------------------------------------
# Toggle: verify_enabled
# ---------------------------------------------------------------------------


async def test_verify_enabled_false_skips_verify_phase(db, fake_redis, fake_proxmox):
    """``verify_enabled=False`` → the built-in verify helper is never
    invoked, even when the action took a snapshot."""
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id, _, _ = await _make_destructive_run(db, verify_enabled=False)

    runner = _runner(status="successful", rc=0)
    verify_mock = MagicMock()

    async def _verify(*args, **kwargs):  # noqa: ARG001
        verify_mock(*args, **kwargs)
        return {"passed": True, "services_ok": True, "packages_ok": True}

    with (
        patch("app.ansible_runtime.runner.run_ansible", return_value=runner),
        patch("app.workflows.steps.verify.run_verification", side_effect=_verify),
    ):
        await _run_action_host_async(run_id, hr_id)

    # Snapshot was taken (snapshot_enabled defaults to True).
    assert len(fake_proxmox.created) == 1
    # Verify helper was NOT invoked — verify_enabled=False short-circuits.
    verify_mock.assert_not_called()

    hr = (await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr_id))).scalar_one()
    # No rollback since playbook succeeded; cleanup did delete the snapshot.
    assert fake_proxmox.rolled_back == []
    assert len(fake_proxmox.deleted) == 1
    assert hr.status == "succeeded"


# ---------------------------------------------------------------------------
# Toggle: auto_rollback
# ---------------------------------------------------------------------------


async def test_auto_rollback_false_keeps_snapshot_on_failure(
    db, fake_redis, fake_proxmox, fake_verify_pass
):
    """``auto_rollback=False`` → when the playbook fails the snapshot is
    NOT reverted, so the operator can inspect / revert manually."""
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id, _, _ = await _make_destructive_run(db, auto_rollback=False)

    # Playbook fails so the rollback branch would normally fire.
    runner = _runner(status="failed", rc=2)
    with patch("app.ansible_runtime.runner.run_ansible", return_value=runner):
        await _run_action_host_async(run_id, hr_id)

    # Snapshot was taken pre-action.
    assert len(fake_proxmox.created) == 1
    # But NOT rolled back — auto_rollback=false honoured.
    assert fake_proxmox.rolled_back == []
    # And NOT deleted — the snapshot is retained for manual recovery
    # (Phase F cleanup only runs on success).
    assert fake_proxmox.deleted == []

    hr = (await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr_id))).scalar_one()
    assert hr.status == "failed"
    assert hr.snapshot_name is not None  # snapshot row preserved


# ---------------------------------------------------------------------------
# Preflight reachability (B1)
# ---------------------------------------------------------------------------


async def test_preflight_failure_fails_fast_without_running_playbook(db, fake_redis):
    """An unreachable host fails at preflight; ``run_ansible`` is never
    called and the host run is marked failed with the preflight reason."""
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id = await _make_simple_run(db)

    async def _unreachable(_host_id, _ssh_key_path):
        return False, "connection timed out"

    run_ansible_mock = MagicMock(return_value=_runner())
    with (
        patch("app.tasks.action_host._preflight_reachable", side_effect=_unreachable),
        patch("app.ansible_runtime.runner.run_ansible", run_ansible_mock),
    ):
        await _run_action_host_async(run_id, hr_id)

    run_ansible_mock.assert_not_called()
    hr = (await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr_id))).scalar_one()
    assert hr.status == "failed"
    assert "host unreachable (preflight)" in (hr.error_message or "")
    assert "connection timed out" in (hr.error_message or "")


async def test_preflight_disabled_skips_probe(db, fake_redis):
    """With ``actions.preflight_enabled=0`` the probe is skipped entirely,
    even if it would have failed, and the playbook runs."""
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id = await _make_simple_run(db)

    preflight_mock = MagicMock()

    async def _would_fail(_host_id, _ssh_key_path):
        preflight_mock()
        return False, "should not be called"

    def _setting(key):
        if key == "actions.preflight_enabled":
            return 0
        return 1800  # ansible.playbook_timeout etc.

    runner = _runner(status="successful", rc=0)
    with (
        patch("app.settings_service.get_setting_cached_typed", side_effect=_setting),
        patch("app.tasks.action_host._preflight_reachable", side_effect=_would_fail),
        patch("app.ansible_runtime.runner.run_ansible", return_value=runner),
    ):
        await _run_action_host_async(run_id, hr_id)

    preflight_mock.assert_not_called()
    hr = (await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr_id))).scalar_one()
    assert hr.status == "succeeded"


async def test_preflight_success_proceeds_to_playbook(db, fake_redis):
    """A reachable host proceeds normally to the playbook run."""
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id = await _make_simple_run(db)

    async def _ok(_host_id, _ssh_key_path):
        return True, None

    runner = _runner(status="successful", rc=0)
    run_ansible_mock = MagicMock(return_value=runner)
    with (
        patch("app.tasks.action_host._preflight_reachable", side_effect=_ok),
        patch("app.ansible_runtime.runner.run_ansible", run_ansible_mock),
    ):
        await _run_action_host_async(run_id, hr_id)

    run_ansible_mock.assert_called_once()
    hr = (await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr_id))).scalar_one()
    assert hr.status == "succeeded"


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------


async def test_a_dry_run_is_check_mode_and_takes_no_snapshot(
    db, fake_redis, fake_proxmox, fake_verify_pass
):
    """A dry run used to set ``ansible_check_mode=True`` as an extra-var.
    ansible-core overwrites that magic var with the real value, so the
    playbook ran for real and changed the host. It is ``--check`` now, and
    because nothing changes, nothing is snapshotted, verified or rolled
    back either."""
    from app.actions.validation import DRY_RUN_PARAM
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id, _, _ = await _make_destructive_run(db)
    run = (await db.execute(select(ActionRun).where(ActionRun.id == run_id))).scalar_one()
    run.parameters = {DRY_RUN_PARAM: True}
    await db.commit()

    run_ansible_mock = MagicMock(return_value=_runner())
    verify = MagicMock()
    with (
        patch("app.ansible_runtime.runner.run_ansible", run_ansible_mock),
        patch("app.workflows.steps.verify.run_verification", verify),
    ):
        await _run_action_host_async(run_id, hr_id)

    run_ansible_mock.assert_called_once()
    kwargs = run_ansible_mock.call_args.kwargs
    assert kwargs["check_mode"] is True
    assert "ansible_check_mode" not in (kwargs["extra_vars"] or {})
    assert fake_proxmox.created == []
    verify.assert_not_called()


async def test_a_real_run_is_not_check_mode(db, fake_redis, fake_proxmox, fake_verify_pass):
    from app.tasks.action_host import _run_action_host_async

    run_id, hr_id, _, _ = await _make_destructive_run(db)

    run_ansible_mock = MagicMock(return_value=_runner())
    with patch("app.ansible_runtime.runner.run_ansible", run_ansible_mock):
        await _run_action_host_async(run_id, hr_id)

    assert run_ansible_mock.call_args_list[0].kwargs["check_mode"] is False
    assert len(fake_proxmox.created) == 1


def test_run_ansible_passes_check_to_ansible_runner(tmp_path):
    """``check_mode`` has to become ``--check`` on the command line; that
    is the only thing that turns check mode on."""
    from app.ansible_runtime.runner import run_ansible

    with patch("ansible_runner.interface.init_runner") as run:
        run.return_value.config.env = {}
        run_ansible(
            playbook_yaml="- hosts: all\n  tasks: []\n",
            inventory_json="{}",
            private_data_dir=str(tmp_path),
            check_mode=True,
        )
        assert run.call_args.kwargs["cmdline"] == "--check"

        run_ansible(
            playbook_yaml="- hosts: all\n  tasks: []\n",
            inventory_json="{}",
            private_data_dir=str(tmp_path),
        )
        assert run.call_args.kwargs["cmdline"] is None
