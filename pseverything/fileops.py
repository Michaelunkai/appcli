from __future__ import annotations

import ctypes
import os
import subprocess
from pathlib import Path


def open_path(path: str) -> tuple[bool, str]:
    target = Path(path)
    if not target.exists():
        return False, "Path no longer exists"
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True, f"Opened {target.name or target}"
    except Exception as exc:
        return False, f"Open failed: {exc}"
    return False, "Open is only implemented on Windows"


def reveal_path(path: str) -> tuple[bool, str]:
    target = Path(path)
    if not target.exists():
        return False, "Path no longer exists"
    try:
        if os.name == "nt":
            if target.is_dir():
                subprocess.Popen(["explorer", str(target)])
            else:
                subprocess.Popen(["explorer", "/select,", str(target)])
            return True, f"Revealed {target.name or target}"
    except Exception as exc:
        return False, f"Reveal failed: {exc}"
    return False, "Reveal is only implemented on Windows"


def rename_path(path: str, new_name: str) -> tuple[bool, str, str | None]:
    current = Path(path)
    if not current.exists():
        return False, "Path no longer exists", None
    name = new_name.strip()
    if not name or any(char in name for char in '<>:"/\\|?*'):
        return False, "Invalid file name", None
    destination = current.with_name(name)
    try:
        current.rename(destination)
    except OSError as exc:
        return False, f"Rename failed: {exc}", None
    return True, f"Renamed to {destination.name}", str(destination)


def copy_text_to_clipboard(text: str) -> bool:
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        payload = text + "\0"
        handle = kernel32.GlobalAlloc(0x0002, len(payload) * 2)
        if not handle:
            return False
        locked = kernel32.GlobalLock(handle)
        if not locked:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(locked, payload.encode("utf-16-le"), len(payload) * 2)
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(13, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def copy_paths(paths: list[str]) -> tuple[bool, str]:
    if not paths:
        return False, "Nothing selected"
    payload = "\n".join(paths)
    return (True, f"Copied {len(paths)} path(s)") if copy_text_to_clipboard(payload) else (False, "Clipboard unavailable")


def recycle_paths(paths: list[str]) -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Recycle Bin delete is only available on Windows"
    existing = [str(Path(path)) for path in paths if Path(path).exists()]
    if not existing:
        return False, "Path no longer exists"

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_bool),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_wchar_p),
        ]

    operation = SHFILEOPSTRUCTW()
    operation.wFunc = 0x0003
    operation.pFrom = "\0".join(existing) + "\0\0"
    operation.fFlags = 0x0040 | 0x0010 | 0x0400
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result == 0 and not operation.fAnyOperationsAborted:
        return True, f"Moved {len(existing)} item(s) to Recycle Bin"
    return False, f"Recycle Bin operation failed with code {result}"
