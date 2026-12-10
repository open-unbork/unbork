"""The built-in provider: Proxmox VE guest snapshots.

It wraps the code that was there before the interface: the mapping lookup
that ``app.ai.snapshots.resolve_target`` did, and the step functions in
``app.workflows.steps``. Those are called through their modules
(``snapshot_step.create_snapshot``), and the API client is looked up on
``app.proxmox.client`` at call time, so a test that patches either still
intercepts the call.

What a VM's storage can do is known here, and only here:
:data:`SNAPSHOT_CAPABLE` (which storage types can snapshot which guest
type) and :data:`NEWEST_ONLY_STORAGE` (which can restore only the newest
snapshot) are the two tables.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.snapshots.provider import GB as _GB
from app.snapshots.provider import (
    Capabilities,
    SnapshotError,
    SnapshotHandle,
    SnapshotInfo,
    VMRef,
)

KIND = "proxmox"

#: Storage types whose snapshots can only be restored when they are the
#: newest one on the disk (ZFS refuses a rollback past a later snapshot).
NEWEST_ONLY_STORAGE = frozenset({"zfspool", "zfs"})

#: Storage types that can snapshot a guest's disks, per guest type, from the
#: Proxmox VE storage documentation ("Available Storage Types", the
#: Snapshots column; PVE 8 and 9). ``qcow2`` means the type can snapshot a
#: VM only when the volume is a qcow2 file: dir, nfs and cifs keep raw
#: images too, and those cannot. LVM can since PVE 9 with qcow2 volumes
#: (snapshot-as-volume-chain). A container's root on a directory-like
#: storage is a plain directory and has no snapshots. Types not listed for
#: a guest type cannot snapshot it; a type missing from :data:`KNOWN_STORAGE`
#: is unknown and left to the snapshot attempt.
SNAPSHOT_CAPABLE: dict[str, dict[str, str]] = {
    "qemu": {
        "zfspool": "yes",
        "zfs": "yes",
        "lvmthin": "yes",
        "rbd": "yes",
        "btrfs": "yes",
        "dir": "qcow2",
        "nfs": "qcow2",
        "cifs": "qcow2",
        "glusterfs": "qcow2",
        "lvm": "qcow2",
    },
    "lxc": {
        "zfspool": "yes",
        "lvmthin": "yes",
        "rbd": "yes",
        "btrfs": "yes",
    },
}

#: Every storage type the table above has an answer for. iSCSI holds LUNs
#: that cannot snapshot; the rest hold no guest disks.
KNOWN_STORAGE = frozenset(
    {
        *SNAPSHOT_CAPABLE["qemu"],
        *SNAPSHOT_CAPABLE["lxc"],
        "iscsi",
        "iscsidirect",
        "cephfs",
        "pbs",
        "esxi",
    }
)

_QEMU_DISK = re.compile(r"^(ide|sata|scsi|virtio|efidisk|tpmstate)\d+$")
_LXC_DISK = re.compile(r"^(rootfs|mp\d+)$")


#: Node storage lists already asked for, while :func:`shared_reads` is open.
_storage_reads: ContextVar[dict[tuple, asyncio.Future] | None] = ContextVar(
    "unbork_proxmox_storage_reads", default=None
)


@contextmanager
def shared_reads() -> Iterator[None]:
    """Read each Proxmox node's storage list once while this is open.

    The group executor and the readiness list check many guests at once,
    and most share a node: without this each guest asked for the same
    list, and a node that did not answer cost one timeout per guest
    instead of one (C-068). Concurrent callers share the one request.
    """
    reads: dict[tuple, asyncio.Future] = {}
    token = _storage_reads.set(reads)
    try:
        yield
    finally:
        _storage_reads.reset(token)
        for fut in reads.values():
            if not fut.done():
                fut.cancel()
            elif not fut.cancelled():
                fut.exception()  # mark it retrieved, so asyncio does not log it


def storage_key(vm: VMRef, storage: str, entry: dict | None) -> str:
    """One storage, named so that two guests on it get the same key: shared
    storage (Ceph, NFS) is one per cluster, local storage one per node."""
    node = vm.ref.get("node_name") or ""
    if entry and entry.get("shared"):
        return f"{node}/{storage}"
    return f"{node}/{vm.ref.get('pve_node')}/{storage}"


@dataclass(frozen=True)
class MemoryPlan:
    """Whether a guest's memory fits in a snapshot, and where it would go."""

    ok: bool
    reason: str = ""
    #: :func:`storage_key` of the state storage, when one was found.
    storage: str | None = None
    #: The guest's memory, in bytes: what a memory snapshot writes there.
    memory_bytes: int = 0
    #: That storage's free space, in bytes, when it reports one.
    avail_bytes: int | None = None


def client_for(node: Any) -> Any:
    """An API client for a configured ``ProxmoxNode``."""
    from app.crypto.encryption import decrypt_ssh_key  # noqa: PLC0415
    from app.crypto.key_management import get_master_key  # noqa: PLC0415
    from app.proxmox import client as proxmox_client  # noqa: PLC0415

    return proxmox_client.ProxmoxClient(
        api_url=node.api_url,
        token_id=node.token_id,
        token_secret=decrypt_ssh_key(node.encrypted_token_secret, get_master_key()),
        verify_ssl=node.verify_ssl,
        ca_cert_pem=node.ca_cert_pem,
    )


def vm_ref(
    host_id: int,
    *,
    client: Any,
    pve_node: str,
    vmid: int,
    vm_type: str = "qemu",
    node_name: str | None = None,
) -> VMRef:
    """A Proxmox :class:`VMRef` from the fields the executors used to carry."""
    return VMRef(
        kind=KIND,
        host_id=host_id,
        ref={
            "client": client,
            "pve_node": pve_node,
            "vmid": vmid,
            "vm_type": vm_type,
            "node_name": node_name,
        },
        label=f"{pve_node}/{vmid}",
    )


def disk_volumes(config: dict, vm_type: str) -> dict[str, str]:
    """``{config key: volume id}`` for a guest's disks, CD-ROMs left out."""
    pattern = _LXC_DISK if vm_type == "lxc" else _QEMU_DISK
    volumes: dict[str, str] = {}
    for key, value in config.items():
        if not pattern.match(key) or not isinstance(value, str) or "media=cdrom" in value:
            continue
        volume = value.split(",", 1)[0]
        if ":" in volume:
            volumes[key] = volume
    return volumes


def disk_storages(config: dict, vm_type: str) -> set[str]:
    """The storage ids a VM's or container's disks are on."""
    return {volume.split(":", 1)[0] for volume in disk_volumes(config, vm_type).values()}


def _can_snapshot_volume(storage_type: str, volume: str, vm_type: str) -> bool | None:
    """True or False from the table; ``None`` for a storage type it does not know."""
    if storage_type not in KNOWN_STORAGE:
        return None
    rule = SNAPSHOT_CAPABLE.get("lxc" if vm_type == "lxc" else "qemu", {}).get(storage_type)
    if rule == "yes":
        return True
    if rule == "qcow2":
        return volume.endswith(".qcow2")
    return False


def memory_timeout_seconds() -> int:
    """``workflow.snapshot_memory_timeout_minutes``, in seconds."""
    from app.settings_service import get_setting_cached_typed  # noqa: PLC0415

    try:
        return (
            max(1, int(get_setting_cached_typed("workflow.snapshot_memory_timeout_minutes"))) * 60
        )
    except Exception:
        return 15 * 60


class ProxmoxSnapshotProvider:
    """Snapshots of a Proxmox VE VM or container through its API."""

    kind = KIND

    # -- resolving ----------------------------------------------------------

    async def resolve(self, db: Any, host_id: int) -> VMRef | None:
        from app.proxmox.models import ProxmoxNode  # noqa: PLC0415
        from app.proxmox.vm_mapping import VMMapping  # noqa: PLC0415

        mapping = (
            await db.execute(select(VMMapping).where(VMMapping.host_id == host_id))
        ).scalar_one_or_none()
        if mapping is None:
            return None
        node = (
            await db.execute(select(ProxmoxNode).where(ProxmoxNode.id == mapping.proxmox_node_id))
        ).scalar_one_or_none()
        if node is None:
            raise SnapshotError(
                f"Host {host_id} maps to VM {mapping.vmid}, but its Proxmox node is no "
                f"longer configured in unbork."
            )
        return vm_ref(
            host_id,
            client=client_for(node),
            pve_node=mapping.pve_node_name,
            vmid=mapping.vmid,
            vm_type=mapping.vm_type,
            node_name=node.name,
        )

    async def resolve_many(
        self, db: Any, host_ids: list[int]
    ) -> dict[int, VMRef | SnapshotError | None]:
        """:meth:`resolve` for many hosts in one joined query (C-068)."""
        from app.proxmox.models import ProxmoxNode  # noqa: PLC0415
        from app.proxmox.vm_mapping import VMMapping  # noqa: PLC0415

        rows = (
            await db.execute(
                select(VMMapping, ProxmoxNode)
                .outerjoin(ProxmoxNode, ProxmoxNode.id == VMMapping.proxmox_node_id)
                .where(VMMapping.host_id.in_(host_ids))
            )
        ).all()
        found: dict[int, VMRef | SnapshotError | None] = dict.fromkeys(host_ids)
        clients: dict[int, Any] = {}
        for mapping, node in rows:
            if node is None:
                found[mapping.host_id] = SnapshotError(
                    f"Host {mapping.host_id} maps to VM {mapping.vmid}, but its Proxmox node "
                    f"is no longer configured in unbork."
                )
                continue
            if node.id not in clients:
                clients[node.id] = client_for(node)
            found[mapping.host_id] = vm_ref(
                mapping.host_id,
                client=clients[node.id],
                pve_node=mapping.pve_node_name,
                vmid=mapping.vmid,
                vm_type=mapping.vm_type,
                node_name=node.name,
            )
        return found

    @staticmethod
    def _parts(ref: Any) -> tuple[Any, str, int, str]:
        r = ref.ref
        return r["client"], r["pve_node"], r["vmid"], r.get("vm_type") or "qemu"

    def handle_for(self, vm: VMRef, name: str, *, include_ram: bool = False) -> SnapshotHandle:
        return SnapshotHandle(
            kind=KIND, host_id=vm.host_id, name=name, ref=vm.ref, include_ram=include_ram
        )

    # -- reading ------------------------------------------------------------

    async def status(self, vm: VMRef) -> str:
        client, pve_node, vmid, vm_type = self._parts(vm)
        answer = await client.get_vm_status(pve_node, vmid, vm_type=vm_type)
        return str((answer or {}).get("status") or "unknown")

    async def list(self, vm: VMRef) -> list[SnapshotInfo]:
        client, pve_node, vmid, vm_type = self._parts(vm)
        return [
            SnapshotInfo(
                name=snap.get("name", ""),
                created_at=snap.get("snaptime"),
                include_ram=bool(snap.get("vmstate")),
                parent=snap.get("parent"),
                description=snap.get("description") or "",
            )
            for snap in await client.list_snapshots(pve_node, vmid, vm_type=vm_type)
            if snap.get("name") != "current"
        ]

    async def config(self, vm: VMRef) -> dict:
        client, pve_node, vmid, vm_type = self._parts(vm)
        return await client.get_vm_config(pve_node, vmid, vm_type=vm_type) or {}

    async def storage_types(self, vm: VMRef) -> list[dict]:
        client, pve_node, _vmid, _vm_type = self._parts(vm)
        reads = _storage_reads.get()
        if reads is None:
            return list(await client.list_node_storage(pve_node) or [])
        key = (vm.ref.get("node_name"), pve_node)
        fut = reads.get(key)
        if fut is None:
            fut = asyncio.ensure_future(client.list_node_storage(pve_node))
            reads[key] = fut
        # Shielded: one caller's timeout must not cancel the others' read.
        return list(await asyncio.shield(fut) or [])

    async def newest_only(self, vm: VMRef) -> bool:
        """Whether the machine's disks can only be restored to their newest snapshot.

        True when it cannot tell (the token may not see the storage): see
        ``app.ai.remediation._newest_only`` for why that is the safe answer.
        """
        _client, _node, vmid, vm_type = self._parts(vm)
        try:
            config = await self.config(vm)
            types = {e.get("storage"): e.get("type") for e in await self.storage_types(vm)}
        except Exception as exc:
            import logging  # noqa: PLC0415

            logging.getLogger(__name__).info(
                "proxmox: could not read the storage of %s: %s", vmid, exc
            )
            return True
        disks = disk_storages(config, vm_type)
        return not disks or any(types.get(d) in (None, *NEWEST_ONLY_STORAGE) for d in disks)

    async def capabilities(self, vm: VMRef, *, min_free_bytes: int = 0) -> Capabilities:
        """Whether this guest can be snapshotted now, and why not.

        Refuses for: a node that does not answer, a guest with no disks, a
        disk on storage that cannot snapshot this guest type, and a disk
        storage with less free space than ``min_free_bytes``. A storage type
        the table does not know is noted in ``details`` and not refused.
        """
        _client, _pve_node, _vmid, vm_type = self._parts(vm)
        node_name = vm.ref.get("node_name") or vm.ref.get("pve_node")
        try:
            # The node's storage first: it is one read per node under
            # shared_reads(), so a node that does not answer costs one
            # timeout for all its guests.
            storages = await self.storage_types(vm)
            config = await self.config(vm)
        except Exception as exc:
            return Capabilities(
                can_snapshot=False,
                can_include_ram=False,
                reasons=(f"Proxmox node {node_name} did not answer: {exc}",),
            )

        volumes = disk_volumes(config, vm_type)
        by_id = {s.get("storage"): s for s in storages}
        reasons: list[str] = []
        unknown: list[str] = []
        free: list[int] = []
        if not volumes:
            reasons.append(f"{vm_type} {vm.ref['vmid']} has no disks to snapshot")
        for key, volume in sorted(volumes.items()):
            storage_id = volume.split(":", 1)[0]
            entry = by_id.get(storage_id) or {}
            storage_type = entry.get("type")
            verdict = _can_snapshot_volume(storage_type or "", volume, vm_type)
            if verdict is None:
                unknown.append(f"{storage_id} ({storage_type or 'type not reported'})")
            elif not verdict:
                why = (
                    "a raw image on"
                    if SNAPSHOT_CAPABLE.get(vm_type, {}).get(storage_type)
                    else "on"
                )
                reasons.append(
                    f"disk {key} is {why} {storage_type} storage {storage_id}, "
                    f"which cannot snapshot a {'container' if vm_type == 'lxc' else 'VM'}"
                )
            avail = entry.get("avail")
            if isinstance(avail, (int, float)):
                free.append(int(avail))
                if min_free_bytes > 0 and avail < min_free_bytes:
                    reasons.append(
                        f"storage {storage_id} has {avail / _GB:.1f} GB free, under the "
                        f"{min_free_bytes / _GB:g} GB floor"
                    )
        details: dict[str, Any] = {
            "storages": sorted({v.split(":", 1)[0] for v in volumes.values()})
        }
        if unknown:
            details["unknown_storage"] = sorted(set(unknown))
        plan = await self.memory_plan(vm, config=config, storages=storages)
        can_ram = plan.ok
        if not can_ram:
            details["ram_reason"] = plan.reason
        else:
            # For the group pre-check, which totals memory per storage.
            details["ram_storage"] = plan.storage
            details["ram_bytes"] = plan.memory_bytes
            details["ram_avail"] = plan.avail_bytes
        # Each reason once, in the order found.
        unique = tuple(dict.fromkeys(reasons))
        return Capabilities(
            can_snapshot=not unique,
            can_include_ram=can_ram,
            restore_points=False,
            free_bytes=min(free) if free else None,
            reasons=unique,
            details=details,
        )

    # -- changing -----------------------------------------------------------

    @staticmethod
    async def _still_running(
        client: Any, pve_node: str, vmid: int, vm_type: str
    ) -> tuple[bool, str]:
        try:
            status = await client.get_vm_status(pve_node, vmid, vm_type=vm_type)
        except Exception as exc:  # noqa: BLE001 - a disk-only snapshot is still taken
            return False, f"could not read VM {vmid}'s state: {exc}"
        if str((status or {}).get("status")) != "running":
            return False, f"VM {vmid} is not running"
        return True, ""

    async def create(
        self,
        vm: VMRef,
        *,
        label: str,
        run_id: int,
        name_prefix: str = "unbork",
        include_ram: bool = False,
        lock_wait_seconds: int = 0,
        on_wait: Callable[[str], None] | None = None,
        capabilities: Capabilities | None = None,
    ) -> SnapshotHandle:
        """Take the snapshot. ``capabilities``, from the pre-check of the
        same run, answers whether memory can be included without asking
        the node again."""
        from app.workflows.steps import snapshot as snapshot_step  # noqa: PLC0415

        client, pve_node, vmid, vm_type = self._parts(vm)
        kwargs: dict[str, Any] = {}
        if name_prefix != "unbork":
            kwargs["name_prefix"] = name_prefix
        if lock_wait_seconds:
            kwargs["lock_wait_seconds"] = lock_wait_seconds
        if on_wait is not None:
            kwargs["on_lock_wait"] = on_wait
        with_ram = False
        if include_ram:
            if capabilities is not None:
                ram_ok = capabilities.can_include_ram
                ram_reason = str((capabilities.details or {}).get("ram_reason") or "")
                if ram_ok:
                    # The pre-check may be minutes old (a quiesce ran since):
                    # a guest stopped meanwhile cannot save its memory.
                    ram_ok, ram_reason = await self._still_running(client, pve_node, vmid, vm_type)
            else:
                ram_ok, ram_reason = await self.memory_possible(vm)
            if ram_ok:
                with_ram = True
                kwargs["include_ram"] = True
                kwargs["task_timeout"] = memory_timeout_seconds()
            elif on_wait is not None:
                # Not a reason to fail the run: the disk-only snapshot is
                # what every run took before memory snapshots.
                on_wait(f"memory not included: {ram_reason}")
        name = await snapshot_step.create_snapshot(
            client, pve_node, vmid, run_id, vm_type, action_key=label, **kwargs
        )
        return SnapshotHandle(
            kind=KIND,
            host_id=vm.host_id,
            name=name,
            ref=vm.ref,
            include_ram=with_ram,
            created_at=datetime.now(UTC),
        )

    async def memory_possible(
        self, vm: VMRef, *, config: dict | None = None, storages: list[dict] | None = None
    ) -> tuple[bool, str]:
        """Whether a snapshot of ``vm`` can hold its memory now, and why not."""
        plan = await self.memory_plan(vm, config=config, storages=storages)
        return plan.ok, plan.reason

    async def memory_plan(
        self, vm: VMRef, *, config: dict | None = None, storages: list[dict] | None = None
    ) -> MemoryPlan:
        """Whether a snapshot of ``vm`` can hold its memory now, and where.

        Only a running ``qemu`` guest with no PCI passthrough, whose state
        storage (``vmstate_storage``, else the first disk's storage) has
        more free space than its memory plus the free-space floor. This
        judges the guest alone; the group pre-check totals the memory of
        every guest sharing a storage (``app.snapshots.precheck``).
        """
        from app.snapshots.precheck import min_free_bytes  # noqa: PLC0415

        client, pve_node, vmid, vm_type = self._parts(vm)
        if vm_type == "lxc":
            return MemoryPlan(False, "a container has no memory snapshot")
        try:
            if config is None:
                config = await self.config(vm)
            if storages is None:
                storages = await self.storage_types(vm)
            status = await client.get_vm_status(pve_node, vmid, vm_type=vm_type)
        except Exception as exc:
            return MemoryPlan(False, f"could not read the VM's state: {exc}")
        if str((status or {}).get("status")) != "running":
            return MemoryPlan(False, f"VM {vmid} is not running")
        passthrough = sorted(k for k in config if k.startswith("hostpci"))
        if passthrough:
            return MemoryPlan(False, f"VM {vmid} has PCI passthrough ({', '.join(passthrough)})")
        state_storage = config.get("vmstate_storage")
        if not state_storage:
            volumes = disk_volumes(config, vm_type)
            first = volumes[sorted(volumes)[0]] if volumes else ""
            state_storage = first.split(":", 1)[0]
        if not state_storage:
            return MemoryPlan(False, f"VM {vmid} has no storage for its memory")
        entry = next((s for s in storages if s.get("storage") == state_storage), {})
        key = storage_key(vm, state_storage, entry)
        avail = entry.get("avail")
        try:
            memory = int(str(config.get("memory") or 512).split(",")[0]) * 1024**2
        except ValueError:
            memory = 512 * 1024**2
        need = memory + min_free_bytes()
        if not isinstance(avail, (int, float)):
            return MemoryPlan(
                False, f"storage {state_storage} does not report its free space", key, memory
            )
        if avail <= need:
            return MemoryPlan(
                False,
                f"storage {state_storage} has {avail / _GB:.1f} GB free, the VM's memory and the "
                f"floor need {need / _GB:.1f} GB",
                key,
                memory,
                int(avail),
            )
        return MemoryPlan(True, "", key, memory, int(avail))

    async def rollback(self, handle: SnapshotHandle, *, start: bool = True) -> None:
        from app.workflows.steps import rollback as rollback_step  # noqa: PLC0415

        client, pve_node, vmid, vm_type = self._parts(handle)
        await rollback_step.revert_and_start(
            client, pve_node, vmid, handle.name, vm_type=vm_type, start=start
        )

    async def rollback_and_recover(
        self, handle: SnapshotHandle, *, host: Any, ssh_key_path: str, db: Any
    ) -> dict[str, Any]:
        """Revert, start, wait for SSH and mark the host out of sync.

        Goes through ``rollback_to_snapshot`` as the executors always did,
        so its log lines and the tests that patch it are unchanged.
        """
        from app.workflows.steps import rollback as rollback_step  # noqa: PLC0415

        client, pve_node, vmid, vm_type = self._parts(handle)
        return await rollback_step.rollback_to_snapshot(
            client, pve_node, vmid, handle.name, host, ssh_key_path, db, vm_type=vm_type
        )

    async def delete(
        self, handle: SnapshotHandle, *, lock_wait_seconds: float | None = None
    ) -> None:
        from app.workflows.steps import cleanup as cleanup_step  # noqa: PLC0415

        client, pve_node, vmid, vm_type = self._parts(handle)
        if lock_wait_seconds is None:
            await cleanup_step.delete_snapshot(client, pve_node, vmid, handle.name, vm_type)
        else:
            await cleanup_step.delete_snapshot(
                client,
                pve_node,
                vmid,
                handle.name,
                vm_type,
                lock_wait_seconds=lock_wait_seconds,
            )


PROXMOX = ProxmoxSnapshotProvider()
