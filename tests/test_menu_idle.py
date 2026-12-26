from __future__ import annotations

import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_jblibs_idle_tests"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package
menu = importlib.import_module(f"{PACKAGE}.c_menu")
term = importlib.import_module(f"{PACKAGE}.term")


class MenuIdleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.patchers = [
            patch.object(menu.c_menu, "run_refresh"),
            patch.object(menu, "cls"),
            patch.object(menu, "sleep"),
            patch.object(menu, "print_processing_status"),
        ]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)

    def view(self):
        return menu.c_menu(menu=[], quitEnable=False)

    def test_long_action_is_not_polled_and_gets_a_fresh_idle_interval(self) -> None:
        root = self.view()
        root.idleExitSafe = True
        now = [0.0]
        observed = []

        def action(item):
            self.assertEqual(observed, [])
            now[0] += 10000
            return menu.onSelReturn()

        item = menu.c_menu_item("Work", "w", action)
        root.menu = [item]
        root.onEnterMenu = lambda: setattr(root, "_selectedItem", item)

        def policy(state):
            observed.append(state.idle_seconds)
            return state.idle_seconds >= 10

        steps = iter((0, 1, 10))

        def key(**kwargs):
            advance = next(steps)
            if advance == 0:
                return "\r"
            now[0] += advance
            return None

        root.idleExitCheck = policy
        with patch.object(menu, "getKey", side_effect=key), patch.object(menu, "monotonic", side_effect=lambda: now[0]):
            self.assertIsNone(root.run())
        self.assertEqual(observed, [1.0, 11.0])

    def test_existing_private_run_in_a_consumer_is_not_overridden(self) -> None:
        class AppMenu(menu.c_menu):
            def _run(self, item):
                raise AssertionError("This application helper is unrelated to the menu loop")

        root = AppMenu(menu=[], quitEnable=False)
        with patch.object(menu, "getKey", return_value=False):
            self.assertIsNone(root.run())

    def test_idle_ends_only_explicitly_safe_menu_and_restores_context(self) -> None:
        for safe in (False, True):
            root = self.view()
            root.idleExitSafe = safe
            root.idleExitCheck = Mock(return_value=True)
            with patch.object(menu, "getKey", side_effect=[None, False]) as key:
                self.assertIsNone(root.run())
            self.assertEqual(key.call_count, 1 if safe else 2)
            self.assertIsNone(menu._idle_session.get())
        root.idleExitCheck = None
        with patch.object(menu, "getKey", return_value=False) as key:
            root.run()
        key.assert_called_once_with(ESC_isExit=True)

    def test_unsaved_parent_protects_safe_child_and_exit_hook_is_not_skipped(self) -> None:
        parent = self.view()
        child = self.view()
        child.idleExitSafe = True
        parent.menu = [menu.c_menu_item("Child", "c", child)]
        parent._selectedItem = parent.menu[0]
        parent.onEnterMenu = lambda: setattr(parent, "_selectedItem", parent.menu[0])
        parent.idleExitCheck = Mock(return_value=True)
        with patch.object(menu, "getKey", side_effect=["\r", None, False, False]) as key:
            parent.run()
        self.assertEqual(key.call_count, 4)
        self.assertEqual(parent.idleExitCheck.call_count, 1)
        self.assertIsNone(menu._idle_session.get())

        root = self.view()
        root.idleExitSafe = True
        root.onExitMenu = Mock()
        root.idleExitCheck = Mock(return_value=True)
        with patch.object(menu, "getKey", side_effect=[None, False]) as key:
            root.run()
        self.assertEqual(key.call_count, 1)
        root.onExitMenu.assert_called_once()

    def test_idle_veto_or_error_keeps_state_without_reentering(self) -> None:
        for response in (False, "cannot close", RuntimeError("guard failed")):
            with self.subTest(response=response):
                root = self.view()
                root.idleExitSafe = True
                root.payload = ["keep"]
                root.onEnterMenu = Mock()
                root.onExitMenu = Mock(side_effect=[response, None])
                root.idleExitCheck = Mock(return_value=True)
                with patch.object(menu, "getKey", side_effect=[None, False]):
                    self.assertIsNone(root.run())
                root.onEnterMenu.assert_called_once()
                self.assertEqual(root.onExitMenu.call_count, 2)
                self.assertEqual(root.payload, ["keep"])
                self.assertIsNone(menu._idle_session.get())

    def test_outer_guard_veto_resumes_parent_after_clean_child_exit(self) -> None:
        parent, child = self.view(), self.view()
        parent.idleExitSafe = child.idleExitSafe = True
        item = menu.c_menu_item("Child", "c", child)
        parent.menu = [item]
        parent.onEnterMenu = Mock(side_effect=lambda: setattr(parent, "_selectedItem", item))
        parent.onExitMenu = Mock(side_effect=[False, None])
        child.onExitMenu = Mock(return_value=None)
        parent.idleExitCheck = Mock(return_value=True)
        with patch.object(menu, "getKey", side_effect=["\r", None, False]):
            self.assertIsNone(parent.run())
        parent.onEnterMenu.assert_called_once()
        child.onExitMenu.assert_called_once()
        self.assertEqual(parent.onExitMenu.call_count, 2)
        self.assertIsNone(menu._idle_session.get())

    def test_clean_child_unwinds_without_running_followup_action(self) -> None:
        parent, child = self.view(), self.view()
        parent.idleExitSafe = child.idleExitSafe = True
        events = []

        def action(item):
            try:
                child.run()
                events.append("apply")
            finally:
                events.append("cleanup")

        item = menu.c_menu_item("Child", "c", action)
        parent.menu = [item]
        parent.onEnterMenu = lambda: setattr(parent, "_selectedItem", item)
        parent.idleExitCheck = Mock(return_value=True)
        with patch.object(menu, "getKey", side_effect=["\r", None]):
            self.assertIsNone(parent.run())
        state = parent.idleExitCheck.call_args.args[0]
        self.assertEqual(state.menus, (parent, child))
        self.assertTrue(state.safe_to_close)
        self.assertEqual(events, ["cleanup"])
        self.assertIsNone(menu._idle_session.get())

    def test_dirty_property_and_policy_error_preserve_menu(self) -> None:
        class Editor(menu.c_menu):
            dirty = True

            @property
            def idleExitSafe(self) -> bool:
                return not self.dirty

        editor = Editor(menu=[], quitEnable=False)
        self.assertFalse(menu.MenuIdleState((editor,), 100).safe_to_close)
        editor.dirty = False
        self.assertTrue(menu.MenuIdleState((editor,), 100).safe_to_close)
        editor.idleExitCheck = Mock(side_effect=RuntimeError("test"))
        with patch.object(menu, "getKey", side_effect=[None, False]), patch.object(menu.log, "exception"):
            editor.run()
        self.assertIsNone(menu._idle_session.get())

    def test_keyboard_timeout_is_distinct_from_cancel_and_restores_terminal(self) -> None:
        with (
            patch.object(term, "set_nonBlocking_terminal_input"),
            patch.object(term, "reset_and_restore_terminal") as restore,
            patch.object(term.time, "monotonic", side_effect=[10, 10.1, 11.1]),
            patch.object(term, "getK", return_value=False),
        ):
            self.assertIsNone(term.getKey(ESC_isExit=True, timeout=1.0))
        restore.assert_called_once()
        with (
            patch.object(term, "set_nonBlocking_terminal_input"),
            patch.object(term, "reset_and_restore_terminal"),
            patch.object(term, "getK", return_value="\x1b"),
            patch.object(term, "_read_escape_sequence", return_value="\x1b"),
        ):
            self.assertIs(term.getKey(ESC_isExit=True, timeout=1.0), False)
        for seconds in (0, -1):
            with self.assertRaises(ValueError):
                term.getKey(timeout=seconds)
