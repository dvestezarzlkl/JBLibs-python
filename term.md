# Terminal backend changes

## 1.3.3

- Optional positive `getKey(timeout=seconds)` bounds a key wait on Ubuntu and
  Windows. Timeout returns `None`, while ESC cancellation remains `False`.
- The terminal mode is restored on timeout. Existing callers without a timeout
  keep the blocking behavior. The [menu idle policy](c_menu.md#ukončení-nečinného-menu)
  owns cooperative menu exit.

## 1.3.0

- Ubuntu retains the existing termios input and CSI/SS3 framing implementation.
- Windows uses the separate `term_windows.WindowsConsole` backend: native getwch,
  canonical arrow/function/Page/Home/End/Delete/Backspace tokens and Ctrl+C.
- Output VT mode is enabled on real Windows console handles and restored at exit.
  Input console modes are not modified by the Windows backend. No stty runs there.
- `c_menu` and input APIs, ESC cancellation and accepted-choice feedback are shared.
- Unix account APIs stay Unix-only; importing UI helpers on Windows no longer
  requires `pwd`. Windows sleep uses time.sleep instead of select on empty sockets.
- Host logging paths recognize Windows absolute paths; log directory creation no
  longer references an absent config module.
- Ubuntu and Windows run the same terminal/menu tests in CI. Only real Unix PTY
  tests are skipped on Windows and remain mandatory on Ubuntu.

Local verification: Ubuntu 24.04, Python 3.12: 278 baseline / 282 updated unit tests
passed, including PTY framing and restore. Windows Python 3.10: terminal suite
55 tests passed, with the Unix-only PTY case skipped; native menu smoke also run.
These are source regression checks, not a production SysApps deployment test.

## Velikost terminálu

Pro rozvržení použij `term.get_terminal_size(fallback=(120, 65))` ze standardní
knihovny. Vlastnosti `columns` a `lines` udávají šířku a výšku v buňkách.
Do limitu pro řádky započítej také záhlaví, nabídku akcí a patičku.
