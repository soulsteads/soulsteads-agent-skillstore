"""Small platform boundary for immutable local submission publication."""

from __future__ import annotations

import ctypes
import errno
import os
import sys


class AtomicPublishUnavailable(OSError):
    """The platform cannot perform the required atomic no-replace move."""


def rename_noreplace(src_dir_fd: int, src: str, dst_dir_fd: int, dst: str) -> None:
    """Move one directory entry without ever replacing an existing target.

    The store supports cooperating writers, but immutable releases still need a
    kernel-enforced no-replace primitive.  A check followed by ``os.rename`` is
    not an acceptable substitute.
    """

    if sys.platform == "linux":
        symbol = "renameat2"
        flags = 1  # RENAME_NOREPLACE
    elif sys.platform == "darwin":
        symbol = "renameatx_np"
        # Darwin follows symlinks before a trailing slash unless explicitly forbidden.
        flags = 0x00000004 | 0x00000010  # RENAME_EXCL | RENAME_NOFOLLOW_ANY
    else:
        raise AtomicPublishUnavailable("atomic no-replace publication is unavailable on this platform")
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = getattr(libc, symbol)
    except AttributeError as exc:
        raise AtomicPublishUnavailable(f"{symbol} is unavailable on this platform") from exc
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(src_dir_fd, os.fsencode(src), dst_dir_fd, os.fsencode(dst), flags) != 0:
        code = ctypes.get_errno()
        if code in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, errno.ENOTSUP):
            raise AtomicPublishUnavailable(f"{symbol} cannot publish exclusively on this filesystem")
        raise OSError(code, os.strerror(code), dst)
