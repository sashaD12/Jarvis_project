import ctypes as ct
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes as wt

MAX_CHARS = 16_000
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 2


def _api() -> tuple[ct.WinDLL, ct.WinDLL]:
    if os.name != "nt":
        raise OSError("Буфер обміну доступний у Windows.")
    user = ct.WinDLL("user32", use_last_error=True)
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    user.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ct.c_int, ct.c_int, ct.c_int, ct.c_int,
        wt.HWND, wt.HMENU, wt.HINSTANCE, ct.c_void_p,
    ]
    user.CreateWindowExW.restype = wt.HWND
    user.DestroyWindow.argtypes = [wt.HWND]
    user.OpenClipboard.argtypes = [wt.HWND]
    user.GetClipboardData.argtypes = [wt.UINT]
    user.GetClipboardData.restype = wt.HANDLE
    user.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user.SetClipboardData.restype = wt.HANDLE
    kernel.GlobalAlloc.argtypes = [wt.UINT, ct.c_size_t]
    kernel.GlobalAlloc.restype = wt.HANDLE
    kernel.GlobalSize.argtypes = [wt.HANDLE]
    kernel.GlobalSize.restype = ct.c_size_t
    kernel.GlobalLock.argtypes = [wt.HANDLE]
    kernel.GlobalLock.restype = ct.c_void_p
    kernel.GlobalUnlock.argtypes = [wt.HANDLE]
    kernel.GlobalFree.argtypes = [wt.HANDLE]
    kernel.GlobalFree.restype = wt.HANDLE
    return user, kernel


@contextmanager
def _opened(user: ct.WinDLL) -> Iterator[None]:
    owner = user.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, -3, None, None, None)
    if not owner:
        raise ct.WinError(ct.get_last_error())
    try:
        for _ in range(10):
            if user.OpenClipboard(owner):
                break
            time.sleep(0.02)
        else:
            raise ValueError("Буфер обміну зайнято. Повторіть запит.")
        try:
            yield
        finally:
            user.CloseClipboard()
    finally:
        user.DestroyWindow(owner)


def get_clipboard_text() -> str:
    user, kernel = _api()
    with _opened(user):
        handle = user.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            raise ValueError("У буфері немає тексту.")
        size = min(kernel.GlobalSize(handle) // 2, MAX_CHARS * 2 + 1)
        pointer = kernel.GlobalLock(handle)
        if not pointer:
            raise ct.WinError(ct.get_last_error())
        try:
            raw = ct.string_at(pointer, size * 2)
        finally:
            kernel.GlobalUnlock(handle)
    end = next((i for i in range(0, len(raw), 2) if raw[i:i + 2] == b"\0\0"), None)
    if end is None or len(text := raw[:end].decode("utf-16-le")) > MAX_CHARS:
        raise ValueError("Завеликий або пошкоджений текст у буфері.")
    return text


def set_clipboard_text(text: str) -> None:
    if not text or "\0" in text or len(text) > MAX_CHARS:
        raise ValueError("Потрібен текст до 16 000 символів без нульових символів.")
    data = (text + "\0").encode("utf-16-le")
    user, kernel = _api()
    handle = kernel.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not handle:
        raise ct.WinError(ct.get_last_error())
    try:
        pointer = kernel.GlobalLock(handle)
        if not pointer:
            raise ct.WinError(ct.get_last_error())
        try:
            ct.memmove(pointer, data, len(data))
        finally:
            kernel.GlobalUnlock(handle)
        with _opened(user):
            if not user.EmptyClipboard() or not user.SetClipboardData(CF_UNICODETEXT, handle):
                raise ct.WinError(ct.get_last_error())
            handle = None
    finally:
        if handle:
            kernel.GlobalFree(handle)
