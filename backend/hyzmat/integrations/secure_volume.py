"""Private, non-public volume directories. Encryption is provided by the host volume."""
import os
import stat
from pathlib import Path


NAMESPACES = frozenset({"kyc", "cv"})


def _check_directory(path: Path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise OSError("private directory must be owned by the runtime UID with mode 0700")
    finally:
        os.close(fd)


def private_namespace(root: Path, namespace: str) -> Path:
    if namespace not in NAMESPACES or not root.is_absolute():
        raise ValueError("invalid private volume namespace")
    # The host mounts an existing private root. Never silently create a missing mount.
    _check_directory(root)
    path = root / namespace
    path.mkdir(mode=0o700, exist_ok=True)
    _check_directory(path)
    return path
