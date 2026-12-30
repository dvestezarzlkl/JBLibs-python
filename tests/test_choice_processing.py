from __future__ import annotations

import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "_jblibs_choice_testpkg"

if PACKAGE_NAME not in sys.modules:
    package = types.ModuleType(PACKAGE_NAME)
    package.__path__ = [str(ROOT)]
    package.__package__ = PACKAGE_NAME
    sys.modules[PACKAGE_NAME] = package

term_module = importlib.import_module(f"{PACKAGE_NAME}.term")
c_menu_module = importlib.import_module(f"{PACKAGE_NAME}.c_menu")
input_module = importlib.import_module(f"{PACKAGE_NAME}.input")
from .test_terminal_input import TerminalInputTests


class ProcessingMessageTests(unittest.TestCase):
    def test_format_supports_python_placeholder_and_percent_alias(self):
        self.assertEqual(
            term_module.format_processing_message(
                "Processing {value} / %v%",
                "\x1b[31mApply\x1b[0m",
            ),
            "Processing Apply / Apply",
        )

    def test_empty_template_disables_output(self):
        with patch("builtins.print") as print_mock:
            term_module.print_processing_status("", "Apply")
        print_mock.assert_not_called()


class CMenuProcessingTests(unittest.TestCase):
    def test_callable_action_emits_feedback_before_callback(self):
        events = []

        def action(_item):
            events.append(("callback", None))
            return c_menu_module.onSelReturn()

        item = c_menu_module.c_menu_item("Apply firewall", "a", action)
        menu = c_menu_module.c_menu(menu=[item], quitEnable=False)

        def progress(template, value):
            events.append(("progress", (template, value)))

        with (
            patch.object(menu, "run_refresh", return_value=True),
            patch.object(c_menu_module, "getKey", side_effect=["a", "\r", KeyboardInterrupt()]),
            patch.object(c_menu_module, "sleep"),
            patch.object(c_menu_module, "cls"),
            patch.object(c_menu_module, "print_processing_status", side_effect=progress),
        ):
            menu.run()

        self.assertGreaterEqual(len(events), 2)
        self.assertEqual(events[0][0], "progress")
        self.assertEqual(events[1][0], "callback")
        self.assertEqual(events[0][1][0], c_menu_module.TXT_PROCESSING_CHOICE)
        self.assertIn("Apply firewall", events[0][1][1])

    def test_item_can_disable_feedback(self):
        item = c_menu_module.c_menu_item(
            "Instant action",
            "i",
            lambda _item: c_menu_module.onSelReturn(),
            processingText="",
        )
        menu = c_menu_module.c_menu(menu=[item], quitEnable=False)

        with (
            patch.object(menu, "run_refresh", return_value=True),
            patch.object(c_menu_module, "getKey", side_effect=["i", "\r", KeyboardInterrupt()]),
            patch.object(c_menu_module, "sleep"),
            patch.object(c_menu_module, "cls"),
            patch.object(c_menu_module, "print_processing_status") as progress,
        ):
            menu.run()

        progress.assert_called_once_with("", item.label)


class InputProcessingTests(unittest.TestCase):
    def test_confirm_reports_localized_selected_value(self):
        with (
            patch.object(input_module, "printBlock"),
            patch.object(input_module, "getKey", return_value="y"),
            patch.object(input_module, "print_processing_status") as progress,
        ):
            result = input_module.confirm("Proceed?")

        self.assertTrue(result)
        progress.assert_called_once_with(
            input_module.TXT_PROCESSING_CHOICE,
            input_module.confirm_choices[0][1],
        )

    def test_select_reports_choice_after_internal_menu_is_removed(self):
        selected = c_menu_module.c_menu_item(
            "Webmin",
            "1",
            lambda _item: c_menu_module.onSelReturn(endMenu=True),
            data="webmin",
        )

        def fake_run(menu):
            self.assertTrue(all(
                not isinstance(item, c_menu_module.c_menu_item)
                or item.processingText == ""
                for item in menu.menu
            ))
            menu._selectedItem = selected

        with (
            patch.object(c_menu_module.c_menu, "run", fake_run),
            patch.object(c_menu_module.c_menu, "getLastSelItem", lambda menu: menu._selectedItem),
            patch.object(c_menu_module.c_menu, "getCalcWidth", return_value=80),
            patch.object(input_module, "reset"),
            patch.object(input_module, "print_processing_status") as progress,
        ):
            result = input_module.select(
                "Choose",
                [input_module.select_item("Webmin", data="webmin")],
            )

        self.assertIs(result.item, selected)
        self.assertEqual(result.calcWidth, 80)
        progress.assert_called_once_with(
            input_module.TXT_PROCESSING_CHOICE,
            selected.label,
        )


class RefreshTests(unittest.TestCase):
    def test_existing_f5_lifecycle_and_explicit_hook_order(self):
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                menu = c_menu_module.c_menu(menu=[], quitEnable=False)
                events = []
                menu.onShowMenu = lambda: events.append('show')
                menu.onShownMenu = lambda: events.append('shown')
                if explicit:
                    menu.onRefresh = lambda: events.append('refresh')
                with patch.object(c_menu_module, 'getKey', side_effect=['\x1b[B', '\x1b[15~', False]), patch.object(c_menu_module, 'sleep'), patch.object(c_menu_module, 'cls'), patch.object(menu, '_c_menu__print', return_value=40), patch.object(c_menu_module.sys, 'stdout'):
                    menu.run()
                self.assertEqual(events, ['show', 'shown'] + (['refresh'] if explicit else []) + ['show', 'shown'])

    def test_explicit_f5_hook_is_not_called_for_navigation(self):
        menu = c_menu_module.c_menu(menu=[], quitEnable=False)
        menu.onRefresh = unittest.mock.Mock()
        with patch.object(menu, 'run_refresh', return_value=True), patch.object(c_menu_module, 'getKey', side_effect=['\x1b[B', '\x1b[15~', False]), patch.object(c_menu_module, 'sleep'), patch.object(c_menu_module, 'cls'):
            menu.run()
        menu.onRefresh.assert_called_once_with()

    def test_paged_refresh_retains_filter_and_uses_new_data(self):
        provider = unittest.mock.Mock(return_value=[input_module.select_item('new label', 'a', 'new-data')])
        def run(menu):
            menu.onShowMenu()
            provider.assert_not_called()
            menu.pattern = input_module.re.compile('label')
            menu.onRefresh()
            menu.onShowMenu()
            self.assertEqual(menu.pattern.pattern, 'label')
            self.assertEqual(menu.menu[0].label.strip(), 'new label')
            menu.accept(menu.menu[0])
        with patch.object(c_menu_module.c_menu, 'run', run), patch.object(input_module, 'reset'), patch.object(input_module, 'print_processing_status'):
            selected = input_module.select(None, [input_module.select_item('old label', 'a', 'old-data')], itemsOnPage=10, refreshItems=provider)
        self.assertEqual(selected.item.data, 'new-data')
        provider.assert_called_once_with()

    def test_failed_provider_does_not_replace_rows(self):
        def run(menu):
            old = menu.rows
            with self.assertRaises(ValueError):
                menu.onRefresh()
            self.assertEqual(menu.rows, old)
        with patch.object(c_menu_module.c_menu, 'run', run), patch.object(input_module, 'reset'):
            input_module.select(None, [input_module.select_item('old', 'a')], itemsOnPage=10, refreshItems=lambda: 'invalid')

    def test_anchored_filter_matches_colored_labels(self):
        def run(menu):
            menu.pattern = input_module.re.compile('^target')
            menu.onShowMenu()
            self.assertEqual([row.data for row in menu.menu], ['target'])
            menu.accept(menu.menu[0])
        rows = [input_module.select_item(term_module.text_color('target row', term_module.en_color.GREEN), 'a', 'target'), input_module.select_item('other', 'b', 'other')]
        with patch.object(c_menu_module.c_menu, 'run', run), patch.object(input_module, 'reset'), patch.object(input_module, 'print_processing_status'):
            self.assertEqual(input_module.select(None, rows, itemsOnPage=10).item.data, 'target')


class PagedSelectTests(unittest.TestCase):
    def test_examples_shared_with_jb_fulltext_table(self) -> None:
        table = importlib.import_module(f"{PACKAGE_NAME}.table")
        cases = json.loads((ROOT / "tests" / "filter_examples.json").read_text(encoding="utf-8"))
        menu = c_menu_module.c_menu([])
        for case in cases:
            with self.subTest(case=case):
                fields = {i: table.TableField("Column", max_width=3) for i in range(len(case["cells"]))}
                line = table.render_table_rows([case["cells"]], fields,
                                              search_columns=case.get("columns")).rows[1]
                menu.filterText = ("re:" if case.get("regex") else "") + case["query"]
                self.assertEqual(menu.filter_matches(c_menu_module.c_menu_item(line)), case["match"])

    def test_scope_is_local_and_never_uses_hidden_or_raw_data(self) -> None:
        scope = c_menu_module.FilterScope
        full = c_menu_module.c_menu([])
        body = c_menu_module.c_menu([])
        body.filterScope = scope.BODY
        right = term_module.text_color("Připojen", term_module.en_color.GREEN)
        item = c_menu_module.c_menu_item("Pobočka", "7", atRight=right, data="private")
        self.assertIs(full.filterScope, scope.FULL)
        for query, in_full, in_body in [
            ("pripojen pobocka", True, False), ("re:pripojen$", True, False),
            ("^pobocka$", False, True), ("private", False, False), ("7", False, False),
        ]:
            with self.subTest(query=query):
                full.filterText = body.filterText = query
                self.assertEqual(full.filter_matches(item), in_full)
                self.assertEqual(body.filter_matches(item), in_body)
        with self.assertRaises(TypeError):
            body.filterScope = "everything"
        self.assertIs(body.filterScope, scope.BODY)
        full.filterText = "pobocka"
        item.hidden = True
        self.assertFalse(full.filter_matches(item))

    def test_select_full_matches_only_permitted_columns_plus_right_value(self) -> None:
        table = importlib.import_module(f"{PACKAGE_NAME}.table")
        line = table.render_table_rows([["Pobočka", "Brno"]], {"cn": ["CN"], "city": ["City"]},
                                       search_columns=["cn"]).rows[1]

        class Label(str):
            search_text = "private"

        def run(menu: c_menu_module.c_menu) -> None:
            for query, matches in [("pobocka online", True), ("Brno", False), ("private", False)]:
                menu.filterText = query
                menu.onShowMenu()
                self.assertEqual(bool(menu.searchItem("1")[0]), matches)
            self.assertFalse(menu.filter_matches(c_menu_module.c_menu_item(Label("public"))))

        with patch.object(c_menu_module.c_menu, "run", run), patch.object(input_module, "reset"):
            input_module.select(None, [input_module.select_item(line, atRight="Online")], itemsOnPage=1)

    def test_scope_preserves_paging_fixed_actions_refresh_and_original_choice(self) -> None:
        table = importlib.import_module(f"{PACKAGE_NAME}.table")
        original, refreshed = object(), object()
        fields = {"cn": table.TableField("CN", max_width=4), "state": ["State"]}

        def choices(value: object) -> list:
            heading, *rows = table.render_table_rows(
                [["new21_ap1", "blocked"], ["new21_ap2", "blocked"]], fields,
                search_columns=["cn"]).rows
            return [c_menu_module.c_menu_item(heading, still=True),
                    input_module.select_item(rows[0], "16", data=original, atRight="Office"),
                    input_module.select_item(rows[1], "17", data=value, atRight="Remote"),
                    input_module.select_item("Add", "n", still=True)]

        def run(menu: c_menu_module.c_menu) -> None:
            for expected in [[], [], ["16"]]:
                menu.set_filter(None)
                menu.onShowMenu()
                self.assertEqual([x.choice for x in menu.menu if x.choice], expected + ["n"])
            menu.next_page(None)
            menu.onRefresh()
            menu.onShowMenu()
            self.assertEqual(menu.filterText, "ap NEW")
            self.assertEqual(menu.menu[1].choice, "17")
            self.assertEqual(menu.menu[1].atRight, "Remote")
            self.assertTrue(menu.menu[0].still)
            menu.accept(menu.menu[1])

        with (patch.object(c_menu_module.c_menu, "run", run), patch.object(input_module, "cls"),
              patch.object(input_module, "get_input", side_effect=["remote", "blocked", "ap NEW"])):
            result = input_module.select(None, choices(original), itemsOnPage=1,
                                         filterScope=c_menu_module.FilterScope.BODY,
                                         refreshItems=lambda: choices(refreshed))
        self.assertIs(result.item.data, refreshed)

    def test_fulltext_sees_complete_formatted_cells_and_right_text(self) -> None:
        table = importlib.import_module(f"{PACKAGE_NAME}.table")
        data = [["new21_kancelář_dlouhý_ap2", "internal-token"]]
        fields = {"cn": table.TableField("CN", max_width=9),
                  "status": table.TableField("Stav", lambda _: "Platný", max_width=4)}
        heading, line = table.render_table_rows(data, fields).rows
        self.assertIsInstance(line, str)
        self.assertNotIn("ap2", line)
        self.assertNotIn("internal-token", line.search_text)
        self.assertEqual(len(term_module.text_remove_terminal_ASCII_ESC(line)), 16)
        original = object()

        def run(menu) -> None:
            for expected in [True, True, True, False, False]:
                self.assertIsNone(menu.set_filter(None))
                menu.onShowMenu()
                self.assertEqual(bool(menu.searchItem("17")[0]), expected)
                self.assertEqual(menu.menu[-1].choice, "n")
            menu.onRefresh()
            menu.onShowMenu()
            self.assertFalse(menu.searchItem("17")[0])
            self.assertIsNone(menu.set_filter(None))
            menu.onShowMenu()
            menu.accept(menu.menu[1])

        def rows() -> list:
            return [c_menu_module.c_menu_item(heading, still=True),
                    input_module.select_item(line, "17", original),
                    input_module.select_item("Add", "n", still=True)]

        with (patch.object(c_menu_module.c_menu, "run", run),
              patch.object(input_module, "cls"),
              patch.object(input_module, "get_input", side_effect=[
                  "new   ap", "PLATNY kancelar", "re:^new.*AP2", "internal-token", "ap3", "",
              ])):
            selected = input_module.select(None, rows(), itemsOnPage=50, refreshItems=rows)
        self.assertIs(selected.item.data, original)
        base = c_menu_module.c_menu()
        with patch.object(base, "keyBind") as bind:
            base.bind_filter("Find", "Search public fields")
            self.assertEqual([call.args[0] for call in bind.call_args_list],
                             [term_module.TerminalKey.F3.value, term_module.TerminalKey.F3_ALT.value])
        with patch.object(input_module, "cls"), patch.object(input_module, "get_input", return_value="server připojen") as prompt:
            base.set_filter(None)
            self.assertEqual(prompt.call_args.kwargs["titleNote"], "Search public fields")
            self.assertTrue(base.menuRecycle)
        self.assertEqual(base.filterText, "server připojen")
        self.assertTrue(base.filter_matches(c_menu_module.c_menu_item("Server", atRight="PRIPOJEN")))
        self.assertFalse(c_menu_module.MenuFilter.compile("10.8.1").search("10x8y1"))

    def test_filter_override_matches_explicit_field_and_skips_fixed_rows(self) -> None:
        rows = [input_module.select_item("one", "1", "Praha"),
                input_module.select_item("two", "2", "Žďár"),
                input_module.select_item("add", "n", still=True)]

        def run(menu) -> None:
            menu.set_filter(None)
            menu.onShowMenu()
            self.assertEqual([x.choice for x in menu.menu], ["2", "n"])

        with (patch.object(c_menu_module.c_menu, "run", run),
              patch.object(input_module, "cls"),
              patch.object(input_module, "get_input", return_value="zdar")):
            input_module.select(None, rows, itemsOnPage=1, filterScope=c_menu_module.FilterScope.BODY,
                                filterMatch=lambda item, pattern: pattern.search(item.data))

    def test_still_preserves_order_filter_refresh_and_empty_actions(self) -> None:
        original, refreshed = object(), object()
        add = object()

        def choices(value: object) -> list:
            return [
                c_menu_module.c_menu_item("Header", still=True),
                input_module.select_item("Alpha", "1", object()),
                c_menu_module.c_menu_item("Middle", still=True),
                input_module.select_item(term_module.text_color("Beta", term_module.en_color.GREEN), "2", value),
                c_menu_module.c_menu_title_label("Actions", still=True),
                input_module.select_item("Add", "n", add, still=True),
            ]

        def run(menu) -> None:
            menu.onShowMenu()
            self.assertEqual(menu.pages, 2)
            self.assertEqual([row.choice for row in menu.menu], ["", "1", "", "", "n"])
            self.assertIs(menu.menu[0], menu.rows[0])
            self.assertIs(menu.menu[2], menu.rows[2])
            menu.next_page(None)
            menu.onShowMenu()
            self.assertEqual([row.choice for row in menu.menu], ["", "", "2", "", "n"])
            self.assertIs(menu.menu[2].data, original)
            self.assertIsNone(menu.searchItem("1")[0])
            menu.set_filter(None)
            menu.onShowMenu()
            self.assertEqual(menu.pages, 1)
            self.assertIs(menu.menu[2].data, original)
            menu.onRefresh()
            menu.onShowMenu()
            self.assertIs(menu.menu[2].data, refreshed)
            menu.set_filter(None)
            menu.onShowMenu()
            self.assertEqual(menu.menu[1].label.strip(), input_module.TXT_SELECT_NO_MATCHES)
            self.assertIsNone(menu.searchItem("2")[0])
            self.assertIsNone(menu.menu[1].onSelect)
            self.assertTrue(menu.menu[-1].still)
            self.assertIs(menu.menu[-1].data, add)
            menu.accept(menu.menu[-1])

        with (
            patch.object(c_menu_module.c_menu, "run", run),
            patch.object(input_module, "get_input", side_effect=["^beta$", "Header|Actions|Add"]),
            patch.object(input_module, "cls"), patch.object(input_module, "reset"),
            patch.object(input_module, "print_processing_status"),
        ):
            result = input_module.select(None, choices(original), itemsOnPage=1,
                                         refreshItems=lambda: choices(refreshed))
        self.assertIs(result.item.data, add)

    def test_page_span_boundary_colors_and_single_page_rotation(self) -> None:
        def run(menu) -> None:
            menu.onShowMenu()
            self.assertEqual(menu.pages, 3)
            self.assertIn("1/3", menu.afterMenu[1])
            self.assertIn("1–12", menu.afterMenu[1])
            gray = term_module.en_color.BRIGHT_BLACK
            self.assertIn(term_module.text_color("Home  PgUp", gray), menu.afterMenu[1])
            menu.next_page(None)
            menu.onShowMenu()
            self.assertIn("13–24", menu.afterMenu[1])
            self.assertNotIn(gray.value, menu.afterMenu[1])
            menu.last_page(None)
            menu.onShowMenu()
            self.assertIn("3/3", menu.afterMenu[1])
            self.assertIn("25–35", menu.afterMenu[1])
            self.assertIn(term_module.text_color("PgDn  End", gray), menu.afterMenu[1])
            menu._selectedItem = menu.menu[-1]
            menu.next_page(None)
            self.assertEqual(menu.getLastSelItem().choice, "35")
            menu.set_filter(None)
            menu.onShowMenu()
            self.assertEqual(menu.pages, 1)
            self.assertNotIn("PgDn", str(menu.afterMenu))
            self.assertIn("F3", str(menu.afterMenu))
            menu.nextItem()
            self.assertEqual(menu.getLastSelItem().choice, "34")
            menu.previous_page(None)
            self.assertEqual(menu.getLastSelItem().choice, "35")
            menu.next_page(None)
            self.assertEqual(menu.getLastSelItem().choice, "34")

        with (
            patch.object(c_menu_module.c_menu, "run", run),
            patch.object(input_module, "get_input", return_value="group-3[34]"),
            patch.object(input_module, "cls"), patch.object(input_module, "reset"),
        ):
            result = input_module.select(None, self.make_items()[:35], itemsOnPage=12)
        self.assertIsNone(result.item)

    def make_items(self):
        return [
            input_module.select_item(f"group-{i:02}", data=("group", i))
            for i in range(50)
        ]

    def test_exact_page_count_filter_clear_invalid_and_stable_values(self):
        items = self.make_items()

        def run(menu):
            menu.onShowMenu()
            self.assertEqual(menu.pages, 2)
            self.assertEqual(menu.menu[0].choice, "1")
            self.assertEqual(menu.menu[24].choice, "25")
            menu.next_page(None)
            menu.onShowMenu()
            self.assertEqual(menu.menu[0].choice, "26")
            self.assertEqual(menu.menu[24].choice, "50")
            menu.next_page(None)
            self.assertEqual(menu.page, 1)
            menu.first_page(None)
            menu.onShowMenu()
            self.assertEqual(menu.page, 0)
            menu.last_page(None)
            menu.onShowMenu()
            self.assertEqual(menu.page, 1)

            menu.set_filter(None)
            menu.onShowMenu()
            self.assertEqual(menu.page, 0)
            self.assertEqual(menu.pages, 1)
            self.assertEqual([row.choice for row in menu.menu[:2]], ["49", "50"])
            self.assertEqual(menu.menu[0].data, ("group", 48))
            invalid = menu.set_filter(None)
            self.assertTrue(invalid.err)
            self.assertEqual(menu.pattern.pattern, "GROUP-4[89]")
            menu.set_filter(None)  # cancel
            self.assertEqual(menu.pattern.pattern, "GROUP-4[89]")
            menu.set_filter(None)  # no matches
            menu.onShowMenu()
            self.assertEqual(menu.pages, 1)
            self.assertFalse(menu.menu[0].choice)
            self.assertIsNone(menu.menu[0].onSelect)
            self.assertIsNone(menu.accept(menu.menu[0]))
            self.assertIsNone(menu.accepted)
            menu.set_filter(None)  # clear
            menu.onShowMenu()
            self.assertEqual(menu.pages, 2)
            self.assertEqual(menu.menu[0].choice, "1")
            menu.last_page(None)
            menu.onShowMenu()
            menu.accept(menu.menu[24])

        with (
            patch.object(c_menu_module.c_menu, "run", run),
            patch.object(input_module, "get_input", side_effect=[
                "GROUP-4[89]", "[", None, "no-match", "",
            ]),
            patch.object(input_module, "reset"),
            patch.object(input_module, "print_processing_status") as progress,
        ):
            result = input_module.select("Groups", items, itemsOnPage=25)
        self.assertEqual(result.item.choice, "50")
        self.assertEqual(result.item.data, ("group", 49))
        self.assertEqual(result.item.label.strip(), "group-49")
        progress.assert_called_once_with(input_module.TXT_PROCESSING_CHOICE, result.item.label)

    def test_keyboard_navigation_filter_and_accept_using_existing_menu(self):
        def refresh(menu, _choice, _first=False):
            if menu.menuRecycle:
                menu.onShowMenu()
            return True

        with (
            patch.object(c_menu_module.c_menu, "run_refresh", refresh),
            patch.object(c_menu_module, "getKey", side_effect=[
                "\x1b[6~", "\x1bOR", "\x1b[15~", "4", "9", "\r",
            ]),
            patch.object(input_module, "get_input", return_value="group-4[89]"),
            patch.object(c_menu_module, "sleep"),
            patch.object(c_menu_module, "cls"),
            patch.object(c_menu_module, "print_processing_status"),
            patch.object(input_module, "reset"),
            patch.object(input_module, "print_processing_status") as progress,
        ):
            result = input_module.select("Groups", self.make_items(), itemsOnPage=25)
        self.assertEqual(result.item.choice, "49")
        self.assertEqual(result.item.data, ("group", 48))
        self.assertEqual(result.item.label.strip(), "group-48")
        progress.assert_called_once_with(input_module.TXT_PROCESSING_CHOICE, result.item.label)

    def test_cancel_does_not_return_highlight_or_emit_feedback(self):
        def run(menu):
            menu.onShowMenu()
            menu._selectedItem = menu.menu[0]
            menu.next_page(None)
            menu.onShowMenu()
            menu._selectedItem = menu.menu[0]

        with (
            patch.object(c_menu_module.c_menu, "run", run),
            patch.object(input_module, "reset"),
            patch.object(input_module, "print_processing_status") as progress,
        ):
            result = input_module.select("Groups", self.make_items(), itemsOnPage=25)
        self.assertIsNone(result.item)
        progress.assert_not_called()

    def test_filter_is_only_f3_and_clears_screen_before_prompt(self):
        calls = []

        def run(menu):
            menu.onShowMenu()
            self.assertEqual([row.choice for row in menu.menu], ["1"])
            self.assertIn(term_module.text_color("F3", term_module.en_color.BRIGHT_CYAN), menu.afterMenu[-1])
            self.assertIn(term_module.text_color("F5", term_module.en_color.BRIGHT_CYAN), menu.afterMenu[-1])
            for key in ("\x1bOR", "\x1b[13~"):
                menu._c_menu__regKeys[key](None)
            self.assertIsNone(menu.pattern)
            self.assertIsNone(menu.accepted)

        with (
            patch.object(c_menu_module.c_menu, "run", run),
            patch.object(input_module, "cls", side_effect=lambda: calls.append("clear")),
            patch.object(input_module, "get_input", side_effect=lambda *a, **k: calls.append("prompt")),
            patch.object(input_module, "reset"),
        ):
            result = input_module.select(
                "Choose", [input_module.select_item("Only item", data=7)], itemsOnPage=12,
            )
        self.assertIsNone(result.item)
        self.assertEqual(calls, ["clear", "prompt", "clear", "prompt"])

    def test_explicit_f_choice_is_not_shadowed_and_bindings_are_local(self):
        outer = c_menu_module.c_menu()
        key = "\x1b[6~"
        original = lambda _item: None
        outer.keyBind(key, original)

        def run(menu):
            menu.onShowMenu()
            self.assertEqual([row.choice for row in menu.menu], ["f"])
            self.assertIs(outer._c_menu__regKeys[key], original)
            self.assertIsNot(menu._c_menu__regKeys, outer._c_menu__regKeys)
            menu.accept(menu.menu[0])

        with (
            patch.object(c_menu_module.c_menu, "run", run),
            patch.object(input_module, "reset"),
            patch.object(input_module, "print_processing_status"),
        ):
            result = input_module.select(
                "Choose", [input_module.select_item("Custom", choice="f", data=7)],
                itemsOnPage=25,
            )
        self.assertEqual(result.item.data, 7)
        self.assertIs(outer._c_menu__regKeys[key], original)

    def test_information_rows_filter_but_cannot_be_accepted(self):
        info = c_menu_module.c_menu_item("protected team")
        choice = input_module.select_item("ordinary team", data=42)

        def run(menu):
            menu.onShowMenu()
            self.assertIsNone(menu.menu[0].onSelect)
            self.assertIsNone(menu.accept(menu.menu[0]))
            self.assertIsNone(menu.accepted)
            menu.set_filter(None)
            menu.onShowMenu()
            self.assertEqual(menu.menu[0].label.strip(), "protected team")
            self.assertFalse(menu.menu[0].choice)
            self.assertIsNone(menu.menu[0].onSelect)
            menu.set_filter(None)
            menu.onShowMenu()
            menu.accept(menu.menu[1])

        with (
            patch.object(c_menu_module.c_menu, "run", run),
            patch.object(input_module, "get_input", side_effect=["protected", ""]),
            patch.object(input_module, "reset"),
            patch.object(input_module, "print_processing_status"),
        ):
            result = input_module.select("Groups", [info, choice], itemsOnPage=25)
        self.assertEqual(result.item.data, 42)
        self.assertIsNone(info.onSelect)

    def test_invalid_page_size_does_not_change_legacy_input(self):
        for size in (-1, 101, True, "25"):
            with self.subTest(size=size), self.assertRaises(ValueError):
                input_module.select("Groups", self.make_items(), itemsOnPage=size)


if __name__ == "__main__":
    unittest.main()
