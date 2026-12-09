from __future__ import annotations

import ctypes
import hashlib
import os
from ctypes import wintypes

AMSI_RESULT_CLEAN = 0
AMSI_RESULT_NOT_DETECTED = 1
AMSI_RESULT_BLOCKED_BY_ADMIN_START = 0x4000
AMSI_RESULT_BLOCKED_BY_ADMIN_END = 0x4FFF
AMSI_RESULT_DETECTED = 0x8000


def _configure_amsi(amsi):
    amsi.AmsiInitialize.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    amsi.AmsiInitialize.restype = ctypes.c_long
    amsi.AmsiUninitialize.argtypes = [ctypes.c_void_p]
    amsi.AmsiUninitialize.restype = None
    amsi.AmsiOpenSession.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    amsi.AmsiOpenSession.restype = ctypes.c_long
    amsi.AmsiCloseSession.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    amsi.AmsiCloseSession.restype = None
    amsi.AmsiScanBuffer.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG, wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)
    ]
    amsi.AmsiScanBuffer.restype = ctypes.c_long


def _scan_with_session(amsi, context, session, data: bytes, filename: str) -> str:
    if len(data) > 0xFFFFFFFF:
        return "unavailable"
    buffer = ctypes.create_string_buffer(data, max(1, len(data)))
    result = ctypes.c_int(-1)
    hr = amsi.AmsiScanBuffer(
        context, ctypes.cast(buffer, ctypes.c_void_p), len(data),
        str(filename)[:1024], session, ctypes.byref(result)
    )
    if hr < 0:
        return "unavailable"

    value = int(result.value)
    if value in (AMSI_RESULT_CLEAN, AMSI_RESULT_NOT_DETECTED):
        return "clean"
    if AMSI_RESULT_BLOCKED_BY_ADMIN_START <= value <= AMSI_RESULT_BLOCKED_BY_ADMIN_END:
        return "blocked"
    if value >= AMSI_RESULT_DETECTED:
        return "detected"
    return "unavailable"


def _open_amsi_session():
    if os.name != "nt":
        raise OSError("AMSI is available only on Windows")
    amsi = ctypes.WinDLL("amsi.dll")
    _configure_amsi(amsi)
    context = ctypes.c_void_p()
    session = ctypes.c_void_p()
    hr = amsi.AmsiInitialize("Roblox Chat", ctypes.byref(context))
    if hr < 0 or not context.value:
        raise OSError("AmsiInitialize failed")
    try:
        hr = amsi.AmsiOpenSession(context, ctypes.byref(session))
        if hr < 0 or not session.value:
            raise OSError("AmsiOpenSession failed")
    except Exception:
        amsi.AmsiUninitialize(context)
        raise
    return amsi, context, session


def _close_amsi_session(amsi, context, session):
    try:
        if session and session.value:
            amsi.AmsiCloseSession(context, session)
    except Exception:
        pass
    try:
        if context and context.value:
            amsi.AmsiUninitialize(context)
    except Exception:
        pass


def scan_buffer(data: bytes, filename: str = "file") -> str:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return "unavailable"
    try:
        payload = bytes(data)
        if len(payload) > 0xFFFFFFFF:
            return "unavailable"
        amsi, context, session = _open_amsi_session()
        try:
            return _scan_with_session(amsi, context, session, payload, filename)
        finally:
            _close_amsi_session(amsi, context, session)
    except Exception as exc:
        print(f"[AMSI] Сканирование недоступно: {exc}")
        return "unavailable"


def _choose_scan_chunk_size() -> int:
    available = None
    if os.name == "nt":
        try:
            class _MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemoryStatus)]
            kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
            if kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                available = int(status.ullAvailPhys)
        except Exception:
            available = None
    if available is None:
        try:
            available = int(os.sysconf("SC_AVPHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
        except Exception:
            available = 2 * 1024 * 1024 * 1024
    return max(1 * 1024 * 1024, min(16 * 1024 * 1024, available // 256))


def scan_file(path: str, filename: str | None = None, *, chunk_size: int | None = None,
              overlap: int = 128 * 1024):
    if os.name != "nt":
        return "unavailable", None
    if chunk_size is None:
        chunk_size = _choose_scan_chunk_size()
    if not isinstance(chunk_size, int) or not (64 * 1024 <= chunk_size <= 64 * 1024 * 1024):
        return "unavailable", None
    if not isinstance(overlap, int) or not (0 <= overlap < chunk_size):
        return "unavailable", None

    amsi = context = session = None
    try:
        before_path = os.stat(path)
        if not os.path.isfile(path):
            return "unavailable", None
        digest = hashlib.sha256()
        total_read = 0
        tail = b""
        scan_name = filename or os.path.basename(path)
        amsi, context, session = _open_amsi_session()
        with open(path, "rb") as stream:
            before_handle = os.fstat(stream.fileno())
            if (before_path.st_dev, before_path.st_ino) != (before_handle.st_dev, before_handle.st_ino):
                return "unavailable", None
            first = True
            while True:
                chunk = stream.read(chunk_size)
                if not chunk:
                    if first:
                        status = _scan_with_session(amsi, context, session, b"", scan_name)
                        if status != "clean":
                            return status, None
                    break
                first = False
                digest.update(chunk)
                total_read += len(chunk)
                payload = tail + chunk if tail else chunk
                status = _scan_with_session(amsi, context, session, payload, scan_name)
                if status != "clean":
                    return status, None
                tail = payload[-overlap:] if overlap else b""
            after_handle = os.fstat(stream.fileno())

        after_path = os.stat(path)
        identity_before = (before_handle.st_dev, before_handle.st_ino)
        identity_after = (after_handle.st_dev, after_handle.st_ino)
        path_identity_after = (after_path.st_dev, after_path.st_ino)
        stable = (
            identity_before == identity_after == path_identity_after
            and before_handle.st_size == after_handle.st_size == total_read
            and before_handle.st_mtime_ns == after_handle.st_mtime_ns
            and after_path.st_size == total_read
            and after_path.st_mtime_ns == after_handle.st_mtime_ns
        )
        if not stable:
            return "unavailable", None
        return "clean", (after_handle.st_size, after_handle.st_mtime_ns, digest.hexdigest())
    except Exception as exc:
        print(f"[AMSI] Сканирование файла недоступно: {exc}")
        return "unavailable", None
    finally:
        if amsi is not None:
            _close_amsi_session(amsi, context, session)


def is_malware(data: bytes, filename: str = "file"):
    status = scan_buffer(data, filename)
    if status == "clean":
        return False
    if status == "detected":
        return True
    return None


def is_malware_file(file_path: str, filename: str = "file", chunk_size: int = 8 * 1024 * 1024,
                    overlap: int = 128 * 1024) -> bool:
    status, _fingerprint = scan_file(file_path, filename, chunk_size=chunk_size, overlap=overlap)
    return status != "clean"
