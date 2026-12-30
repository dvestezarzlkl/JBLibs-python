"""Exercise the actual documented examples and easily confused menu contracts."""
from __future__ import annotations

import importlib
import io
from pathlib import Path
import re
import sys
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = '_jblibs_doc_testpkg'
if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT)]
    sys.modules[PACKAGE] = package
menu_module = importlib.import_module(f'{PACKAGE}.c_menu')


class DocumentationTests(unittest.TestCase):
    def example(self, marker: str, filename: str = 'c_menu.md') -> types.ModuleType:
        blocks = re.findall(r'```python\n(.*?)```', (ROOT / filename).read_text(encoding='utf-8'), re.S)
        code = next(block for block in blocks if marker in block)
        name = f'{PACKAGE}.example_{len(sys.modules)}'
        module = types.ModuleType(name)
        sys.modules[name] = module
        self.addCleanup(sys.modules.pop, name)
        exec(compile(code.replace('libs.JBLibs', PACKAGE), filename, 'exec'), module.__dict__)
        return module

    def run_menu(self, menu: menu_module.c_menu, keys: list[object]) -> str | None:
        with patch.object(menu_module, 'getKey', side_effect=keys), patch.object(menu_module, 'sleep'), patch.object(menu_module, 'cls'), patch.object(menu_module.sys, 'stdout', io.StringIO()):
            return menu.run()

    def test_all_python_blocks_are_valid_syntax(self) -> None:
        blocks = re.findall(r'```python\n(.*?)```', (ROOT / 'c_menu.md').read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 8)
        for index, code in enumerate(blocks):
            with self.subTest(block=index):
                compile(code, 'c_menu.md', 'exec')

    def test_filter_scope_and_column_examples(self) -> None:
        self.example("def choose_host")
        self.example("assert line.search_text", "table.md")

    def test_paged_table_example_returns_source_or_action(self) -> None:
        example = self.example("def profile_items", "table.md")
        for keys, expected in (
            (["\x1b[6~", "\r"], example.profiles[12]),
            (["\x1b[F", "\x1b[15~", "n", "\r"], "add"),
            ([False], None),
        ):
            with (
                self.subTest(keys=keys),
                patch.object(importlib.import_module(f"{PACKAGE}.input"), "reset"),
                patch.object(menu_module, "getKey", side_effect=keys),
                patch.object(menu_module, "sleep"),
                patch.object(menu_module.sys, "stdout", io.StringIO()),
            ):
                result = example.choose_profile()
                if isinstance(expected, dict):
                    self.assertIs(result, expected)
                else:
                    self.assertEqual(result, expected)

    def test_application_base_header_and_action_example(self) -> None:
        example = self.example('class AppMenu')
        menu = example.MainMenu()
        self.assertIsNone(self.run_menu(menu, ['a', '\r', False]))
        self.assertEqual(menu.count, 1)
        self.assertIn('localhost', str(menu.subTitle))
        self.assertIn('Počet akcí: 1', str(menu.subTitle))

    def test_submenu_data_mapping_draft_result_and_reopen_cancel(self) -> None:
        example = self.example('class ProfileMenu')
        catalog = example.CatalogMenu()
        original = catalog.profile
        # Enter the submenu, edit immutable draft, save back through onAfterSelect.
        self.assertIsNone(self.run_menu(catalog, ['p', '\r', 't', '\r', 's', '\r', False]))
        self.assertTrue(original.enabled)
        self.assertFalse(catalog.profile.enabled)
        self.assertIs(catalog.profile, catalog.editor.result)
        self.assertIs(catalog.editor._mData, original)
        self.assertIs(catalog.editor._runSelItem.data, original)
        # Reopening must clear the old result; ESC must not apply it again.
        accepted = catalog.profile
        self.assertIsNone(self.run_menu(catalog, ['p', '\r', False, False]))
        self.assertIsNone(catalog.editor.result)
        self.assertIs(catalog.profile, accepted)

    def test_header_blocks_example_renders_with_framework(self) -> None:
        example = self.example('heading = c_menu_block_items')
        output: list[str] = []
        example.menu._c_menu__print(toOut=output)
        text = '\n'.join(output)
        self.assertIn('/example/config', text)
        self.assertIn('5 identit', text)
        self.assertLess(text.index('aktuálním snímkem'), text.index('Identity'))

    def test_false_skips_after_callback_but_none_does_not(self) -> None:
        for value in (False, None):
            with self.subTest(value=value):
                after = Mock()
                item = menu_module.c_menu_item('Action', 'a', lambda item: value, after)
                menu = menu_module.c_menu([item], quitEnable=False)
                self.run_menu(menu, ['a', '\r', False])
                self.assertEqual(after.call_count, 0 if value is False else 1)

    def test_closing_message_needs_explicit_exit_result_to_reach_parent(self) -> None:
        item = menu_module.c_menu_item('Close', 'a', lambda item: menu_module.onSelReturn(err='local-only', endMenu=True))
        menu = menu_module.c_menu([item], quitEnable=False)
        self.assertIsNone(self.run_menu(menu, ['a', '\r']))
        menu.onExitMenu = lambda: 'parent-error'
        self.assertEqual(self.run_menu(menu, ['a', '\r']), 'parent-error')

    def test_precheck_receives_context_before_rendering(self) -> None:
        value = object()
        item = menu_module.c_menu_item('Open', 'o', data=value)
        menu = menu_module.c_menu([], quitEnable=False)
        def precheck() -> str:
            self.assertIs(menu._mData, value)
            self.assertIs(menu._runSelItem, item)
            return 'blocked'
        menu.onEnterMenu = precheck
        menu.onExitMenu = Mock()
        self.assertEqual(menu.run(item), 'blocked')
        menu.onExitMenu.assert_not_called()


if __name__ == '__main__':
    unittest.main()
