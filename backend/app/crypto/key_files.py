"""A place for a decrypted private key while one command runs.

Every caller that writes a key for ssh, git or ansible-runner gets its file
here: on tmpfs (``/dev/shm``) when the system has one, so the key never
reaches a disk, and in the default temp directory when it does not (a
hardened container without ``/dev/shm``). The caller deletes it.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)
_warned = False

#: Preferred directory for key files: memory-backed, never written to disk.
TMPFS = "/dev/shm"  # nosec B108 - mkstemp picks a random, 0600 name in it


def key_tempfile(prefix: str) -> str:
    """An empty 0600 file for a private key, on tmpfs when there is one."""
    global _warned
    key_dir = TMPFS if Path(TMPFS).is_dir() else None
    if key_dir is None and not _warned:
        _warned = True
        logger.warning(
            "%s is missing: private keys are written to %s (0600, deleted after use)",
            TMPFS,
            tempfile.gettempdir(),
        )
    fd, path = tempfile.mkstemp(dir=key_dir, prefix=prefix, suffix=".key")
    os.close(fd)
    return path
