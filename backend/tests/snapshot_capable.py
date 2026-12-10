"""A Proxmox client stand-in's answers to the snapshot pre-check (C-005).

Destructive runs ask the provider whether the VM can be snapshotted before
they start, which reads the VM's config and the node's storage. Fakes that
only model snapshot calls inherit this to answer "yes": one disk on
lvm-thin storage with plenty of free space.
"""


class SnapshotCapable:
    storage_avail = 500 * 1024**3

    async def get_vm_config(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        key = "rootfs" if vm_type == "lxc" else "scsi0"
        return {key: f"local-lvm:vm-{vmid}-disk-0,size=32G"}

    async def list_node_storage(self, pve_node):  # noqa: ARG002
        return [{"storage": "local-lvm", "type": "lvmthin", "avail": self.storage_avail}]


def warn_on_unsnapshottable():
    """Patch ``actions.unsnapshottable_host`` to ``warn``, its default: the
    behaviour from before the pre-check. Tests whose subject is something
    else say so, so they do not depend on the default."""
    from unittest.mock import patch

    return patch("app.snapshots.precheck.unsnapshottable_policy", return_value="warn")


def refuse_on_unsnapshottable():
    """Patch ``actions.unsnapshottable_host`` to ``refuse``, for tests of
    the refusal."""
    from unittest.mock import patch

    return patch("app.snapshots.precheck.unsnapshottable_policy", return_value="refuse")
