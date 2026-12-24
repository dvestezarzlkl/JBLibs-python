"""Native Windows console backend; no effect on Unix terminal handling.

Special keys are exposed as the same CSI/SS3 sequences used by term.getKey.
Only output VT mode is enabled, restored at exit; getwch does not change stdin
console modes. Redirected streams are never treated as interactive consoles.
"""
from __future__ import annotations

import atexit
from collections import deque
from typing import Callable
import time


def decode_key(first: str, next_char: Callable[[], str]) -> str:
    """Normalize one getwch key; consume exactly one suffix for extended keys."""
    if first == '\x03':
        raise KeyboardInterrupt
    if first == '\b':
        return '\x7f'  # c_menu uses the Unix DEL contract for Backspace.
    if first not in ('\x00', '\xe0'):
        return first
    suffix = next_char()
    return {
        'H': '\x1b[A', 'P': '\x1b[B', 'M': '\x1b[C', 'K': '\x1b[D',
        'I': '\x1b[5~', 'Q': '\x1b[6~', 'G': '\x1b[H', 'O': '\x1b[F',
        'R': '\x1b[2~', 'S': '\x1b[3~', ';': '\x1bOP', '<': '\x1bOQ',
        '=': '\x1bOR', '>': '\x1bOS', '?': '\x1b[15~', '@': '\x1b[17~',
        'A': '\x1b[18~', 'B': '\x1b[19~', 'C': '\x1b[20~', 'D': '\x1b[21~',
        '\x85': '\x1b[23~', '\x86': '\x1b[24~',
    }.get(suffix, '\x1b[999~')


class WindowsConsole:
    """Lazy console access. Construction performs no WinAPI calls."""

    def __init__(self) -> None:
        self._pending: deque[str] = deque()
        self._restore_output: Callable[[], object] | None = None

    def enable_output(self) -> None:
        """Enable ANSI on a real stdout console; leave pipes unchanged."""
        if self._restore_output is not None:
            return
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetStdHandle.argtypes = [wintypes.DWORD]
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = kernel.GetStdHandle(-11 & 0xffffffff)
        mode = wintypes.DWORD()
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            if not kernel.SetConsoleMode(handle, mode.value | 4):
                raise OSError('Console does not support virtual terminal output')
            self._restore_output = lambda: kernel.SetConsoleMode(handle, mode.value)
            atexit.register(self.restore_output)

    def restore_output(self) -> None:
        """Restore precisely the mode saved before enabling VT output."""
        if self._restore_output is not None:
            restore, self._restore_output = self._restore_output, None
            restore()

    def read(self, timeout: float | None = None) -> str | bool:
        """Read one canonical character using the same timeout contract as getK."""
        import msvcrt
        if self._pending:
            return self._pending.popleft()
        deadline = time.monotonic() + timeout if timeout else None
        while not msvcrt.kbhit():
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        key = decode_key(msvcrt.getwch(), msvcrt.getwch)
        self._pending.extend(key)
        return self._pending.popleft()
