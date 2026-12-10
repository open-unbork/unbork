"""Manifest schema for action playbooks.

An action manifest is a YAML file that declares how unbork should present
and invoke a playbook: display name, version, parameters, and safety flags.
Manifests are the data-driven replacement for the hardcoded ``register()``
calls that used to live in ``registry.py``.

Convention: each action lives in its own directory under ``<pack>/actions/``.
The manifest is ``<pack>/actions/<key>/manifest.yml``; it names a playbook
relative to its own directory (conventionally ``playbook.yml``). The pack
loader discovers manifests by globbing ``actions/*/manifest.yml`` and
resolves the playbook file named in ``playbook``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Extra-vars unbork sets on the playbooks of an action with quiesce hooks.
#: ``unbork_quiesced`` (true) reaches the main and verify playbooks of a
#: quiesced run; ``unbork_run_outcome`` reaches the unquiesce playbook.
#: A group run sets each of them per member through a lookup table it
#: also passes (``unbork_quiesced_hosts``, ``unbork_run_outcomes``): as
#: extra-vars, so a play's own ``vars:`` default can never mask them, as it
#: would an inventory host var.
QUIESCED_VAR = "unbork_quiesced"
RUN_OUTCOME_VAR = "unbork_run_outcome"
QUIESCED_HOSTS_VAR = "unbork_quiesced_hosts"
RUN_OUTCOMES_VAR = "unbork_run_outcomes"
RESERVED_EXTRA_VARS = frozenset(
    {QUIESCED_VAR, RUN_OUTCOME_VAR, QUIESCED_HOSTS_VAR, RUN_OUTCOMES_VAR}
)


class ManifestParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    type: Literal["string", "int", "bool", "choice"]
    default: Any = None
    required: bool = False
    choices: list[str] | None = None
    help_text: str | None = None


class MetricsBackendMapping(BaseModel):
    """Maps a host's Grafana destinations onto a pack's playbook vars.

    When present, the action-dispatch layer fills these extra-vars per host
    from the Mimir and Loki instances that host resolves to (its own
    assignment, else its highest-priority group's, else the default; see
    ``app.grafana.service.resolve_host_instance``), so e.g.
    unbork-playbooks' alloy-install action ships to the same backend unbork
    queries for that host, without the operator re-typing URLs. Keeping the
    var *names* in the manifest means unbork core never hardcodes
    ``alloy_*``.
    """

    model_config = ConfigDict(extra="forbid")

    #: Playbook var to receive the Prometheus/Mimir remote-write URL.
    prometheus_push_var: str | None = None
    #: Playbook var to receive the Loki push URL.
    loki_push_var: str | None = None
    #: Playbook var to receive the Mimir tenant (X-Scope-OrgID).
    org_id_var: str | None = None
    #: Playbook var to receive the Loki tenant (X-Scope-OrgID), taken from
    #: the Loki instance's ``org_id``. Omitted when the instance has none.
    loki_tenant_var: str | None = None
    #: Playbook vars to receive ``true`` when the Mimir / Loki instance has
    #: TLS verification turned off (``verify_ssl = false``), else ``false``.
    prometheus_tls_skip_verify_var: str | None = None
    loki_tls_skip_verify_var: str | None = None


class ActionManifest(BaseModel):
    # ``extra='ignore'`` so older manifests carrying retired fields
    # (notably ``execution_mode``) don't fail validation. New manifests
    # should still avoid unknown keys; the loader's strictness is now in
    # the test suite + lint, not in the runtime validator.
    model_config = ConfigDict(extra="ignore")

    key: str
    name: str
    description: str
    icon: str
    playbook: str = Field(description="Playbook filename relative to the manifest's directory.")
    version: str
    estimated_duration: str
    destructive: bool = False
    allow_on_protected: bool = Field(
        default=False,
        description=(
            "Whether the action may run on a protected host (one unbork never "
            "writes configuration to). Leave it False unless the action only "
            "reads, such as a report. A group run leaves protected members "
            "out unless this is True."
        ),
    )
    supports_group: bool = True
    supports_host: bool = True
    supports_fleet: bool = Field(
        default=False,
        description=(
            "Whether the action makes sense across every host in the inventory. "
            "Conservative default — flip to True only for truly fleet-wide work "
            "like drift checks or state collection."
        ),
    )
    parameters: list[ManifestParameter] = Field(default_factory=list)

    @field_validator("key")
    @classmethod
    def _reserved_underscore_prefix(cls, v: str) -> str:
        if v.startswith("_"):
            raise ValueError(
                "Action keys starting with '_' are reserved for built-in "
                "pseudo-actions (e.g. '_builtin.sync'). Pick a key that "
                "begins with a letter."
            )
        return v

    verify_playbook: str | None = Field(
        default=None,
        description=(
            "Optional filename (relative to the manifest's directory) of a "
            "second playbook that decides post-run success. When set, unbork "
            "runs it after the main playbook against the same host with the "
            "same extra_vars and pack roles; the Ansible exit status becomes "
            "the verification result. Only fires for destructive actions on "
            "hosts with a Proxmox VM mapping — same gate as the built-in "
            "health check it replaces."
        ),
    )
    verify_timeout_seconds: int = Field(
        default=300,
        description=(
            "Budget for the verify playbook. Prevents a slow probe from "
            "stalling snapshot cleanup. Ignored when verify_playbook is "
            "unset."
        ),
    )
    quiesce_playbook: str | None = Field(
        default=None,
        description=(
            "Optional filename (relative to the manifest's directory) of a "
            "playbook that stops writes on the host before unbork snapshots "
            "it: maintenance mode, writers stopped, a database checkpoint. "
            "With nothing written between the snapshot and a rollback, the "
            "rollback loses nothing. Runs only when a snapshot will be "
            "attempted (destructive action, snapshot enabled, Proxmox VM "
            "mapping, not a dry run). Requires unquiesce_playbook. The main "
            "and verify playbooks then receive unbork_quiesced=true, so a "
            "verify playbook must pass while the host is quiesced."
        ),
    )
    unquiesce_playbook: str | None = Field(
        default=None,
        description=(
            "Optional filename of the playbook that reopens the host. unbork "
            "runs it after verify and after any rollback, also when the run "
            "fails, times out or raises, with unbork_run_outcome set to "
            "'succeeded', 'failed' or 'rolled_back'. After a rollback the "
            "VM is back in its quiesced state, so the playbook must work on "
            "the reverted system too, and it must be safe to run twice. "
            "Requires quiesce_playbook."
        ),
    )
    quiesce_timeout_seconds: int = Field(
        default=300,
        ge=1,
        le=86400,
        description=(
            "Budget for each of the quiesce and unquiesce playbooks. Ignored when they are unset."
        ),
    )

    @model_validator(mode="after")
    def _quiesce_pair(self) -> ActionManifest:
        if (self.quiesce_playbook is None) != (self.unquiesce_playbook is None):
            raise ValueError(
                "quiesce_playbook and unquiesce_playbook go together: declare "
                "both or neither. A host quiesced with no way to reopen it is "
                "an outage."
            )
        reserved = {p.key for p in self.parameters} & RESERVED_EXTRA_VARS
        if reserved:
            raise ValueError(
                f"Parameter key(s) {sorted(reserved)} are reserved: unbork sets "
                "them itself around a quiesced run."
            )
        return self

    ai_verify_prompt: str | None = Field(
        default=None,
        description=(
            "What the AI verify step should confirm after this action, in "
            "plain language -- e.g. 'Confirm the kernel booted the new "
            "version and no service failed to start.' unbork collects the "
            "evidence (services, packages, load, disk, recent errors) and "
            "asks the configured AI provider to answer PASS, FAIL, or "
            "INCONCLUSIVE about it. Only fires for destructive actions on "
            "hosts with a Proxmox VM mapping, and only when no "
            "verify_playbook is declared -- a pack that ships its own "
            "verify playbook is already answering this question in code. "
            "Requires ai.enabled and a configured provider; without them "
            "the step is skipped."
        ),
    )
    ai_verify_fail_closed: bool = Field(
        default=False,
        description=(
            "What an INCONCLUSIVE AI verdict means for this action. False "
            "(the default) treats it as a pass: a verdict nobody can read "
            "is not evidence that anything is wrong, and a failed "
            "verification can restore a pre-change snapshot. Set True for "
            "an action where an unverifiable outcome is itself "
            "unacceptable -- a firmware or kernel upgrade you would rather "
            "roll back than leave in an unknown state. A stated PASS or "
            "FAIL is honoured either way; this only decides the middle."
        ),
    )
    metrics_backend: MetricsBackendMapping | None = Field(
        default=None,
        description=(
            "Opt-in mapping that lets unbork inject each host's Grafana "
            "destinations (URLs, tenants, TLS verification) into this action's "
            "playbook vars at dispatch (e.g. unbork-playbooks' alloy-install "
            "action). unbork also "
            "always injects unbork_host_id / unbork_hostname for per-host "
            "runs so shipped metrics are queryable back."
        ),
    )
    playbook_timeout_seconds: int | None = Field(
        default=None,
        description=(
            "Per-action wall-clock budget for the MAIN playbook, in seconds. "
            "The effective timeout is max(this, the global "
            "'ansible.playbook_timeout' setting) — i.e. this is a floor the "
            "action guarantees for itself, while operators can still widen "
            "every playbook globally. Leave unset to use the global setting "
            "alone. Use this for long-running actions (e.g. package upgrades) "
            "whose duration the short global default can't accommodate."
        ),
    )
    post_run_sync: list[
        Literal[
            "packages",
            "resolver",
            "services",
            "hosts-file",
            "cron",
            "linux-users",
            "firewall",
        ]
    ] = Field(
        default_factory=list,
        description=(
            "Modules whose desired state should be re-enforced (synced) "
            "after the action succeeds. Each named module is dispatched "
            "through the normal sync pipeline against the same target "
            "host (per-host fan-out for group-dispatched actions). "
            "Semantics are 'push unbork's desired state', NOT 'collect "
            "current state' -- only declare modules where re-enforcing "
            "the existing config is what the action wants. Skipped on "
            "dry-run and on action failure. Module names must match "
            "``CANONICAL_ORDER`` in ``app/ansible_runtime/composer.py``."
        ),
    )

    @field_validator("post_run_sync")
    @classmethod
    def _dedup_post_run_sync(cls, v: list[str]) -> list[str]:
        # Preserve declaration order; drop duplicates so dispatch fires
        # at most one SyncJob per module per run.
        seen: set[str] = set()
        out: list[str] = []
        for m in v:
            if m not in seen:
                seen.add(m)
                out.append(m)
        return out

    post_run_register: dict[str, list[dict[str, Any]]] = Field(
        default_factory=dict,
        description=(
            "Resources to register as host-scope overrides in unbork's "
            "desired-state model after the action succeeds. Top-level "
            "keys are canonical module names (packages, resolver, "
            "services, hosts-file, cron, linux-users, firewall); each "
            "value is a list of dicts validated against the module's "
            "REST API Create schema. ``host_id`` is implicit -- the "
            "rows are inserted with host_id=<action target> and "
            "group_id=NULL. Per-host fan-out for group-dispatched "
            "actions; rows added for every member host where the "
            "action succeeded. Conflicts (uniqueness collisions with "
            "existing rows) are skipped silently and logged so "
            "operator-declared rows win over action-declared ones. "
            "Use this for actions that install resources unbork "
            "should manage going forward (e.g. install Alloy + "
            "register alloy.service + alloy package). Do NOT use "
            "actions to mutate firewall, hosts-file, resolver, or "
            "SSH-keys without first declaring them here or via "
            "unbork's UI/API -- those modules purge unknown entries "
            "on next sync."
        ),
    )

    @field_validator("post_run_register")
    @classmethod
    def _validate_post_run_register(
        cls, v: dict[str, list[dict[str, Any]]]
    ) -> dict[str, list[dict[str, Any]]]:
        # Lazy import to avoid pulling app.packages/services/... at
        # action-module import time (manifest is loaded very early in
        # the FastAPI lifespan + Celery worker_ready boot).
        from app.actions.register_schemas import (
            CREATE_SCHEMAS,
            VALID_MODULE_NAMES,
        )

        cleaned: dict[str, list[dict[str, Any]]] = {}
        for module, items in v.items():
            if module not in VALID_MODULE_NAMES:
                raise ValueError(
                    f"post_run_register: unknown module {module!r}. Valid: "
                    f"{sorted(VALID_MODULE_NAMES)}"
                )
            if not isinstance(items, list):
                raise ValueError(f"post_run_register.{module}: must be a list of dicts")
            schema = CREATE_SCHEMAS[module]
            cleaned_items: list[dict[str, Any]] = []
            for i, item in enumerate(items):
                if not isinstance(item, dict):
                    raise ValueError(f"post_run_register.{module}[{i}]: must be a dict")
                # Reject authorized_keys on linux-users: granting SSH
                # access from a manifest is too privileged to auto-install
                # without explicit operator confirmation.
                if module == "linux-users" and item.get("authorized_keys"):
                    raise ValueError(
                        f"post_run_register.linux-users[{i}]: 'authorized_keys' is not "
                        "allowed via post_run_register. SSH key grants are too privileged "
                        "to auto-install from a manifest -- declare the user via "
                        "post_run_register, then the operator can add keys via the UI/API."
                    )
                # Validate against the existing module Create schema.
                # Re-export as model_dump() so we store the validated /
                # default-filled shape, not the raw author input.
                validated = schema(**item)
                cleaned_items.append(validated.model_dump())
            if cleaned_items:
                cleaned[module] = cleaned_items
        return cleaned
