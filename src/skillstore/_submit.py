"""Small platform boundary for immutable local submission publication."""

from __future__ import annotations

import ctypes
import errno
import os


class AtomicPublishUnavailable(OSError):
    """The platform cannot perform the required atomic no-replace move."""


def rename_noreplace(src_dir_fd: int, src: str, dst_dir_fd: int, dst: str) -> None:
    """Move one directory entry without ever replacing an existing target.

    The store supports cooperating writers, but immutable releases still need a
    kernel-enforced no-replace primitive.  A check followed by ``os.rename`` is
    not an acceptable substitute.
    """

    if os.name != "posix" or not hasattr(os, "uname") or os.uname().sysname != "Linux":
        raise AtomicPublishUnavailable("atomic no-replace publication is unavailable on this platform")
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        renameat2 = libc.renameat2
    except AttributeError as exc:
        raise AtomicPublishUnavailable("renameat2(RENAME_NOREPLACE) is unavailable on this platform") from exc
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    if renameat2(src_dir_fd, os.fsencode(src), dst_dir_fd, os.fsencode(dst), 1) != 0:
        code = ctypes.get_errno()
        if code in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, errno.ENOTSUP):
            raise AtomicPublishUnavailable("renameat2(RENAME_NOREPLACE) is unavailable on this filesystem")
        raise OSError(code, os.strerror(code), dst)
