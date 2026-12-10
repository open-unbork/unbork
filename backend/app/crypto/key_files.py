"""A place for a decrypted private key while one command runs.

Every caller that writes a key for ssh, git or ansible-runner gets its file
here: on tmpfs (``/dev/shm``) when the system has one, so the key never
reaches a disk, and in the default temp directory when it does not (a
hardened container without ``/dev/shm``). The caller deletes it.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

#: Preferred directory for key files: memory-backed, never written to disk.
TMPFS = "/dev/shm"  # nosec B108 - mkstemp picks a random, 0600 name in it


def key_tempfile(prefix: str) -> str:
    """An empty 0600 file for a private key, on tmpfs when there is one."""
    key_dir = TMPFS if Path(TMPFS).is_dir() else None
    fd, path = tempfile.mkstemp(dir=key_dir, prefix=prefix, suffix=".key")
    os.close(fd)
    return path
