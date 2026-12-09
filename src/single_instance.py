from __future__ import annotations
import ctypes
import os
import tempfile
from pathlib import Path

_MUTEX_NAME = r"Local\RobloxChat_OnlyOneInstance_v1"
_MUTEX_HANDLE = None
_LOCK_FILE = None


def acquire_single_instance() -> bool:
    global _MUTEX_HANDLE, _LOCK_FILE
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_mutex = kernel32.CreateMutexW
        create_mutex.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        create_mutex.restype = ctypes.c_void_p
        handle = create_mutex(None, False, _MUTEX_NAME)
        if not handle:
            return False
        if ctypes.get_last_error() == 183:
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle
        return True

    try:
        lock_path = str(Path(tempfile.gettempdir()) / "RobloxChat_OnlyOneInstance.lock")
        lock_file = open(lock_path, "a+b")
        if os.name == "posix":
            import fcntl
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock_file.close()
                return False
        else:
            import msvcrt
            try:
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                lock_file.close()
                return False
        _LOCK_FILE = lock_file
        return True
    except Exception:
        return False
