from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "_jblibs_testpkg"

if PACKAGE_NAME not in sys.modules:
    package = types.ModuleType(PACKAGE_NAME)
    package.__path__ = [str(ROOT)]
    package.__package__ = PACKAGE_NAME
    sys.modules[PACKAGE_NAME] = package

c_menu_module = importlib.import_module(f"{PACKAGE_NAME}.c_menu")


class CMenuGlobalTitleTests(unittest.TestCase):
    def tearDown(self):
        c_menu_module.c_menu.globalTitle = None

    def test_global_title_is_prepended_to_menu_title(self):
        c_menu_module.c_menu.globalTitle = c_menu_module.c_menu_block_items([
            ("Host", "server-01"),
        ])
        menu = c_menu_module.c_menu(
            menu=[],
            quitEnable=False,
            title=c_menu_module.c_menu_block_items([("Disk manager", "c")]),
        )
        out = []

        menu._c_menu__print(toOut=out)

        text = "\n".join(out)
        self.assertIn("Host", text)
        self.assertIn("server-01", text)
        self.assertLess(text.index("Host"), text.index("Disk manager"))

    def test_global_title_can_be_callable_and_disabled_per_menu(self):
        c_menu_module.c_menu.globalTitle = lambda: c_menu_module.c_menu_block_items([
            ("Host", "server-02"),
        ])
        visible = c_menu_module.c_menu(menu=[], quitEnable=False, title="Visible")
        hidden = c_menu_module.c_menu(menu=[], quitEnable=False, title="Hidden")
        hidden.showGlobalTitle = False
        visible_out = []
        hidden_out = []

        visible._c_menu__print(toOut=visible_out)
        hidden._c_menu__print(toOut=hidden_out)

        self.assertIn("server-02", "\n".join(visible_out))
        self.assertNotIn("server-02", "\n".join(hidden_out))


class CMenuRenderTests(unittest.TestCase):
    def test_information_and_disabled_rows_do_not_render_false_state(self):
        item = c_menu_module.c_menu_item
        info = item("Information")
        legacy_info = item("Other info", enabled=False)
        blocked = item("Blocked action", "longkey", Mock(), enabled=False,
                       atRight="BLOCKED")
        enabled = item("Normal action", "a", Mock())
        menu = c_menu_module.c_menu(
            menu=[info, legacy_info, blocked, enabled], quitEnable=False,
        )
        menu._selectedItem = blocked
        rows = menu._print_getMenuList([info, legacy_info, blocked, enabled], 80)
        self.assertEqual(rows[0][0].rstrip(), "      Information")
        self.assertEqual(rows[1][0].rstrip(), "      Other info")
        self.assertEqual([rows[2][0].rstrip(), rows[2][1]], ["      Blocked action", "BLOCKED"])
        self.assertEqual(rows[3][0].rstrip(), "  a - Normal action")
        self.assertEqual(menu.searchItem("longkey"), (None, False))
        menu.nextItem()
        self.assertIs(menu._selectedItem, enabled)
        self.assertIsNone(menu.searchItem("Information")[0])

    def test_run_refresh_flushes_render_before_input_wait(self):
        menu = c_menu_module.c_menu(menu=[], quitEnable=False)
        fake_stdout = Mock()
        fake_input = types.ModuleType(f"{PACKAGE_NAME}.input")
        fake_input.setMinMessageWidth = Mock()

        with (
            patch.dict(
                sys.modules,
                {f"{PACKAGE_NAME}.input": fake_input},
            ),
            patch.object(c_menu_module.sys, "stdout", fake_stdout),
        ):
            menu.run_refresh("")

        fake_stdout.write.assert_called()
        fake_stdout.flush.assert_called_once_with()


class CMenuKeyboardInterruptTests(unittest.TestCase):
    def run_with_mocked_screen(self, menu, get_key_side_effect):
        with (
            patch.object(menu, "run_refresh", return_value=True),
            patch.object(c_menu_module, "getKey", side_effect=get_key_side_effect),
            patch.object(c_menu_module, "sleep"),
            patch.object(c_menu_module, "cls"),
        ):
            return menu.run()

    def test_ctrl_c_while_waiting_exits_through_on_exit_menu(self):
        menu = c_menu_module.c_menu(menu=[], quitEnable=False)
        menu.onExitMenu = Mock(return_value=None)

        result = self.run_with_mocked_screen(menu, KeyboardInterrupt())

        self.assertIsNone(result)
        menu.onExitMenu.assert_called_once_with()

    def test_ctrl_c_respects_on_exit_veto_and_keeps_menu_running(self):
        menu = c_menu_module.c_menu(menu=[], quitEnable=False)
        menu.onExitMenu = Mock(side_effect=[False, None])

        result = self.run_with_mocked_screen(
            menu,
            [KeyboardInterrupt(), KeyboardInterrupt()],
        )

        self.assertIsNone(result)
        self.assertEqual(menu.onExitMenu.call_count, 2)
        self.assertIsInstance(menu.lastReturn, c_menu_module.onSelReturn)

    def test_escape_respects_on_exit_veto_and_keeps_menu_running(self):
        menu = c_menu_module.c_menu(menu=[], quitEnable=False)
        menu.onExitMenu = Mock(side_effect=[False, None])

        result = self.run_with_mocked_screen(menu, [False, False])

        self.assertIsNone(result)
        self.assertEqual(menu.onExitMenu.call_count, 2)

    def test_end_menu_action_respects_on_exit_veto(self):
        item = c_menu_module.c_menu_item(
            "Back-like action",
            "a",
            lambda _item: c_menu_module.onSelReturn(endMenu=True),
        )
        menu = c_menu_module.c_menu(menu=[item], quitEnable=False)
        menu.onExitMenu = Mock(side_effect=[False, None])

        result = self.run_with_mocked_screen(
            menu,
            ["a", "\r", KeyboardInterrupt()],
        )

        self.assertIsNone(result)
        self.assertEqual(menu.onExitMenu.call_count, 2)

    def test_keyboard_interrupt_from_active_action_is_not_swallowed(self):
        def interrupted_action(_item):
            raise KeyboardInterrupt()

        item = c_menu_module.c_menu_item(
            "Interrupting action",
            "a",
            interrupted_action,
        )
        menu = c_menu_module.c_menu(menu=[item], quitEnable=False)

        with self.assertRaises(KeyboardInterrupt):
            self.run_with_mocked_screen(menu, ["a", "\r"])


term_module = importlib.import_module(f"{PACKAGE_NAME}.term")


class TerminalKeyFramingTests(unittest.TestCase):
    def read_keys(self, stream, count, **kwargs):
        with (
            patch.object(term_module, "set_nonBlocking_terminal_input"),
            patch.object(term_module, "reset_and_restore_terminal") as restore,
            patch.object(term_module, "getK", side_effect=stream),
        ):
            results = [term_module.getKey(**kwargs) for _ in range(count)]
        self.assertEqual(restore.call_count, count)
        return results

    def test_rapid_arrows_are_separate_and_do_not_consume_enter(self):
        keys = ["\x1b[B"] * 100 + ["\x1b[A", "\r"]
        self.assertEqual(
            self.read_keys(list("".join(keys)), len(keys), ESC_isExit=True),
            keys,
        )

    def test_application_cursor_mode_and_function_keys(self):
        stream = "\x1bOB\x1bOA\x1b[15~\x1bOP\x1b[1;5D"
        self.assertEqual(
            self.read_keys(list(stream), 5, ESC_isExit=True),
            ["\x1b[B", "\x1b[A", "\x1b[15~", "\x1bOP", "\x1b[1;5D"],
        )

    def test_incomplete_sequence_does_not_become_back(self):
        self.assertEqual(
            self.read_keys(["\x1b", "[", False, "\x1b", False], 2, ESC_isExit=True),
            ["\x1b[", False],
        )

    def test_resynchronizes_after_incomplete_sequence(self):
        self.assertEqual(
            self.read_keys(list("\x1b[\x1b[B"), 1, ESC_isExit=True),
            ["\x1b[B"],
        )

    def test_filtered_prompt_ignores_escape_sequences(self):
        self.assertEqual(
            self.read_keys(list("\x1b[By"), 1, forKeys="yn"),
            ["y"],
        )

    def test_sleep_ms_is_preserved_as_public_compatibility_export(self):
        helper_module = importlib.import_module(f"{PACKAGE_NAME}.helper")
        self.assertIs(term_module.sleep_ms, helper_module.sleep_ms)

    def test_enter_and_explicit_escape_contract(self):
        self.assertEqual(self.read_keys(["\r"], 1, ENTER_isExit=True), [True])
        self.assertEqual(self.read_keys(["Q"], 1, q_isExit=True), [False])
        self.assertEqual(self.read_keys(["\x1b", False], 1, ESC_isExit=True), [False])

    @unittest.skipIf(sys.platform == 'win32', 'Unix PTY regression; runs on Ubuntu')
    def test_real_pty_queued_and_fragmented_input(self):
        import os
        import termios
        import threading
        import time

        master, slave = os.openpty()
        try:
            with os.fdopen(slave, "r", closefd=False) as stdin:
                original = termios.tcgetattr(slave)
                real_getK = term_module.getK

                def bounded_read(timeout=None):
                    result = real_getK(timeout if timeout is not None else 2.0)
                    if timeout is None and not result:
                        raise AssertionError("TTY input unexpectedly missing")
                    return result

                with (
                    patch.object(term_module.sys, "stdin", stdin),
                    patch.object(term_module, "getK", side_effect=bounded_read),
                ):
                    term_module.set_nonBlocking_terminal_input()
                    os.write(master, b"\x1b[B\x1b[B\x1b[A\x1b[15~")
                    for expected in ("\x1b[B", "\x1b[B", "\x1b[A", "\x1b[15~"):
                        self.assertEqual(term_module.getKey(ESC_isExit=True), expected)
                    self.assertEqual(termios.tcgetattr(slave), original)

                    # Simulate an SSH fragment gap beyond the former 100 ms.
                    term_module.set_nonBlocking_terminal_input()
                    os.write(master, b"\x1b")

                    def fragment():
                        time.sleep(0.15)
                        os.write(master, b"[")
                        time.sleep(0.05)
                        os.write(master, b"B")

                    writer = threading.Thread(target=fragment)
                    writer.start()
                    try:
                        self.assertEqual(term_module.getKey(ESC_isExit=True), "\x1b[B")
                    finally:
                        writer.join()
                    self.assertEqual(termios.tcgetattr(slave), original)

                    term_module.set_nonBlocking_terminal_input()
                    os.write(master, b"\x1b")
                    self.assertIs(term_module.getKey(ESC_isExit=True), False)
                    self.assertEqual(termios.tcgetattr(slave), original)
        finally:
            term_module.reset_and_restore_terminal()
            os.close(slave)
            os.close(master)


class CMenuSpecialKeyTests(unittest.TestCase):
    def test_unknown_escape_token_does_not_clear_highlight_or_exit(self):
        selected = []
        def action(item):
            selected.append(item.choice)
            return c_menu_module.onSelReturn(endMenu=True)

        menu = c_menu_module.c_menu(menu=[
            c_menu_module.c_menu_item("First", "1", action),
            c_menu_module.c_menu_item("Second", "2", action),
            c_menu_module.c_menu_item("Third", "3", action),
        ], quitEnable=False)

        def refresh(*args):
            if menu._selectedItem is None:
                menu.nextItem()
            return True

        menu.onExitMenu = Mock(return_value=None)
        with (
            patch.object(menu, "run_refresh", side_effect=refresh),
            patch.object(c_menu_module, "getKey", side_effect=[
                "\x1b[B", "\x1b[99~", "\x1b[", "\x1b[", "\r", False
            ]),
            patch.object(c_menu_module, "sleep"),
            patch.object(c_menu_module, "cls"),
            patch.object(c_menu_module, "print_processing_status"),
        ):
            menu.run()
        self.assertEqual(selected, ["2"])
        menu.onExitMenu.assert_called_once_with()


    def test_registered_function_key_still_receives_selected_item(self):
        menu = c_menu_module.c_menu(menu=[
            c_menu_module.c_menu_item("First", "1", lambda item: None),
            c_menu_module.c_menu_item("Second", "2", lambda item: None),
        ], quitEnable=False)
        handler = Mock(return_value=None)
        menu.keyBind("\x1bOQ", handler)

        def refresh(*args):
            if menu._selectedItem is None:
                menu.nextItem()
            return True

        with (
            patch.object(menu, "run_refresh", side_effect=refresh),
            patch.object(c_menu_module, "getKey", side_effect=[
                "\x1b[B", "\x1bOQ", False
            ]),
            patch.object(c_menu_module, "sleep"),
            patch.object(c_menu_module, "cls"),
        ):
            menu.run()
        handler.assert_called_once()
        self.assertEqual(handler.call_args.args[0].choice, "2")


if __name__ == "__main__":
    unittest.main()
