"""Windows mapping tests also run on Ubuntu without importing msvcrt/WinAPI."""
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

NAME = '_jblibs_windows_testpkg'
package = types.ModuleType(NAME)
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules.setdefault(NAME, package)
backend = importlib.import_module(NAME + '.term_windows')


class WindowsKeys(unittest.TestCase):
    def test_shared_arrow_navigation_and_function_sequences(self):
        for suffix, result in [('H', '\x1b[A'), ('P', '\x1b[B'), ('M', '\x1b[C'),
                               ('K', '\x1b[D'), ('I', '\x1b[5~'), ('Q', '\x1b[6~'),
                               ('G', '\x1b[H'), ('O', '\x1b[F'), ('=', '\x1bOR')]:
            reader = Mock(return_value=suffix)
            self.assertEqual(backend.decode_key('\xe0', reader), result)
            reader.assert_called_once_with()

    def test_character_enter_escape_and_unknown_keys(self):
        reader = Mock()
        for value in ('č', 'a', '\r', '\x1b'):
            self.assertEqual(backend.decode_key(value, reader), value)
        reader.assert_not_called()
        self.assertEqual(backend.decode_key('\b', reader), '\x7f')
        self.assertEqual(backend.decode_key('\x00', lambda: '?'), '\x1b[15~')
        self.assertEqual(backend.decode_key('\x00', lambda: 'unknown'), '\x1b[999~')
        with self.assertRaises(KeyboardInterrupt):
            backend.decode_key('\x03', reader)

    def test_one_key_at_a_time_and_timeout(self):
        raw = iter(['\xe0', 'H', 'a'])
        console = backend.WindowsConsole()
        fake = types.SimpleNamespace(kbhit=lambda: True, getwch=lambda: next(raw))
        with patch.dict(sys.modules, {'msvcrt': fake}):
            self.assertEqual(''.join(console.read() for _ in range(3)), '\x1b[A')
            self.assertEqual(console.read(), 'a')
        with patch.dict(sys.modules, {'msvcrt': types.SimpleNamespace(kbhit=lambda: False)}):
            self.assertIs(console.read(.001), False)

    def test_output_restored_only_once(self):
        console = backend.WindowsConsole()
        restore = Mock()
        console._restore_output = restore
        console.restore_output()
        console.restore_output()
        restore.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
