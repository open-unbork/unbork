"""Whether a failed destructive run may roll a host back on its own (C-004).

A host is ``auto`` (revert on failure, as always), ``confirm`` (keep the
snapshot and wait for a person) or ``never`` (keep it; a person restores it
in the hypervisor by hand). An unset mode is the default: ``confirm`` for a
host marked ``stateful``, ``auto`` otherwise (D-27).

A run that quiesced the host successfully wrote nothing a rollback could
lose, so for that run a ``confirm`` that comes only from the stateful
default becomes ``auto`` (D-53). A stored ``confirm`` and ``never`` hold.

Every decision about ``hosts.stateful`` and ``hosts.rollback_mode`` is
made here: callers load the two columns and pass them in, and the
executors call :func:`decide`. Group inheritance, if it ever comes,
belongs here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from app.models.host import RollbackMode

#: ``action_host_runs.rollback_state`` values.
ROLLED_BACK = "rolled_back"
ROLLBACK_FAILED = "rollback_failed"
AWAITING_CONFIRMATION = "awaiting_confirmation"
KEPT = "kept"
ROLLING_BACK = "rolling_back"
DECLINED = "declined"

#: States in which the snapshot must stay: the reaper leaves it alone.
HELD_STATES = (AWAITING_CONFIRMATION, ROLLING_BACK)

#: Where a host's mode for one run came from.
PolicySource = Literal["stored", "stateful default", "default", "quiesced"]


@dataclass(frozen=True)
class RollbackPolicy:
    """A host's rollback mode for one run, and where it came from."""

    mode: RollbackMode
    source: PolicySource

    @property
    def automatic(self) -> bool:
        return self.mode is RollbackMode.auto


def stored_mode(value: str | None) -> RollbackMode | None:
    """The stored mode, or None for the default (and for anything unknown)."""
    try:
        return RollbackMode(value) if value else None
    except ValueError:
        return None


def rollback_policy(stateful: bool, mode: str | None, *, quiesced: bool = False) -> RollbackPolicy:
    """The policy from the two host columns, for a run that did or did not quiesce."""
    stored = stored_mode(mode)
    if stored is not None:
        return RollbackPolicy(stored, "stored")
    if stateful:
        if quiesced:
            return RollbackPolicy(RollbackMode.auto, "quiesced")
        return RollbackPolicy(RollbackMode.confirm, "stateful default")
    return RollbackPolicy(RollbackMode.auto, "default")


def effective_rollback_mode(host: Any, *, quiesced: bool = False) -> RollbackMode:
    """The mode that applies to ``host`` (a ``Host`` row or anything shaped like one)."""
    return rollback_policy(
        bool(getattr(host, "stateful", False)),
        getattr(host, "rollback_mode", None),
        quiesced=quiesced,
    ).mode


def not_run_lines(hostname: str, policy: RollbackPolicy, snapshot_name: str) -> tuple[str, str]:
    """The two ``[rollback]`` lines a run logs when it does not revert the host.

    The second line is also the sentence appended to the host run's error.
    """
    first = (
        f"[rollback] not run: {hostname} has rollback_mode={policy.mode.value}"
        f"{' (stateful)' if policy.source == 'stateful default' else ''}; "
        f"snapshot {snapshot_name} kept"
    )
    if policy.mode is RollbackMode.confirm:
        advice = (
            f"Rollback of {hostname} waits for confirmation: confirm or decline it on the "
            f"run page. Snapshot {snapshot_name} is kept until then."
        )
    else:
        advice = (
            f"{hostname} is never rolled back automatically: restore snapshot "
            f"{snapshot_name} in the hypervisor by hand if needed."
        )
    return first, f"[rollback] {advice}"


@dataclass(frozen=True)
class RollbackDecision:
    """What a failed run does with a host's snapshot, decided in one place
    for both executors (C-069)."""

    policy: RollbackPolicy
    #: Lines for the run log, in order.
    lines: tuple[str, ...]
    #: ``awaiting_confirmation`` or ``kept`` when the host is not reverted
    #: now; None when it is (the rollback's outcome sets the state then).
    state: str | None
    #: The sentence appended to the host run's error when not reverted.
    note: str | None

    @property
    def automatic(self) -> bool:
        return self.policy.automatic


def decide(
    hostname: str,
    stateful: bool,
    mode: str | None,
    *,
    quiesced: bool,
    snapshot_name: str,
) -> RollbackDecision:
    """Whether a failed run reverts ``hostname`` now, and what it logs."""
    policy = rollback_policy(stateful, mode, quiesced=quiesced)
    lines: list[str] = []
    if policy.source == "quiesced":
        lines.append(
            f"[rollback] {hostname} is stateful; the run quiesced it, so nothing "
            "written in the window is lost: rolling back automatically"
        )
    if policy.automatic:
        return RollbackDecision(policy, tuple(lines), None, None)
    first, advice = not_run_lines(hostname, policy, snapshot_name)
    state = AWAITING_CONFIRMATION if policy.mode is RollbackMode.confirm else KEPT
    return RollbackDecision(
        policy, (*lines, first, advice), state, advice.removeprefix("[rollback] ")
    )
