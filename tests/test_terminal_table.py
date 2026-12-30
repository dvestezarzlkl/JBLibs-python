"""Verify terminal table formats, callbacks and displayed widths."""

import importlib
from pathlib import Path
import sys
import types
import unittest


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_jblibs_testpkg"

if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT)]
    package.__package__ = PACKAGE
    sys.modules[PACKAGE] = package

table = importlib.import_module(f"{PACKAGE}.table")
term = importlib.import_module(f"{PACKAGE}.term")


class TableTests(unittest.TestCase):
    def test_search_columns_use_public_display_order_and_final_text_before_clipping(self) -> None:
        fields = {"cn": table.TableField("Client", max_width=6),
                  "note": ["Note"], "state": ["State", "raw", lambda raw, text: "Připojen"]}
        record = {"cn": "Pobočka_dlouhá", "note": "Ignored", "state": "internal", "key": "hidden"}
        original = table.render_table_rows([record], fields)
        limited = table.render_table_rows([record], fields, search_columns=[2, "cn", 0])
        self.assertEqual(limited, original)
        row = limited.rows[1]
        self.assertIn("Ignored", row)
        self.assertNotIn("dlouhá", row)
        self.assertEqual(row.search_text, "Pobočka_dlouhá Připojen")
        # Position refers to output order even with reordered numeric source keys.
        rows = table.render_table_rows([["x", "y"]], {1: ["B"], 0: ["A"]}, search_columns=[0])
        self.assertEqual(rows.rows[1].search_text, "y")
        self.assertEqual(table.render_table_rows([record], fields, search_columns=[]).rows[1].search_text, "")

    def test_invalid_search_columns_fail_even_before_rows_exist(self) -> None:
        for invalid in ("cn", b"cn", ["other"], [True], [-1], [1], [0.0]):
            with self.subTest(invalid=invalid), self.assertRaises((TypeError, ValueError)):
                table.render_table_rows([], {"cn": ["CN"]}, search_columns=invalid)

    def test_table_width_shares_space_without_clipping_the_search_text(self) -> None:
        data = [["new21_dalas_ap1", "10.8.88.2", "OK"]]
        fields = {"cn": table.TableField("CN", max_width=24), "ip": ["IP"], "s": ["S"]}
        lines, width = table.render_table_rows(iter(data), fields, max_width=24)
        self.assertEqual(width, 24)
        self.assertEqual(lines[1], "new21_d… | 10.8.88… | OK")
        self.assertIn("new21_dalas_ap1", lines[1].search_text)
        self.assertEqual(table.render_table(data, fields, max_width=24), ("\n".join(lines), 24))
        self.assertEqual(table.render_table_rows(data, fields, max_width=100),
                         table.render_table_rows(data, fields))
        with self.assertRaises(ValueError):
            table.render_table(data, fields, max_width=6)

    def test_dictionary_rows_format_then_pass_original_value_to_callback(self) -> None:
        seen = []

        def finish(raw: object, formatted: str) -> str:
            seen.append((raw, formatted))
            return term.text_color(formatted, term.en_color.BRIGHT_GREEN)

        text, width = table.render_table(
            [{"label": "PHP", "version": "8.2", "value": "2.345"}],
            {"label": ["Název"], "value": ["Val", "num|2", finish], "version": ["Verze", "raw"]},
        )
        self.assertEqual(seen, [("2.345", "2.35")])
        self.assertEqual(term.text_remove_terminal_ASCII_ESC(text), "Název | Val  | Verze\nPHP   | 2.35 | 8.2  ")
        self.assertEqual(width, 20)
        self.assertIn(term.text_color("2.35", term.en_color.BRIGHT_GREEN), text)

    def test_sequence_rows_accept_positions_and_static_formatter(self) -> None:
        def decorate(raw: object) -> str:
            return f"[{raw}]"

        text, width = table.render_table([["PHP", "4.8", 3]], {
            "name": table.TableField("Name", decorate), "count": ["N", "int"], 2: ["V", "num(1)"],
        }, separator=" ")
        self.assertEqual(text, "Name  N V  \n[PHP] 4 3.0")
        self.assertEqual(width, 11)

    def test_truncation_uses_display_cells_and_preserves_color_resets(self) -> None:
        def colored(_raw: object, formatted: str) -> str:
            return term.text_color(formatted, term.en_color.BRIGHT_YELLOW)

        text, width = table.render_table([["入力"], ["e\u0301x"]], {0: ["Dlouhá", "raw", colored, 3]})
        heading, wide, combining = text.splitlines()
        self.assertEqual(heading, "Dl…")
        self.assertEqual(wide, term.text_color("入…", term.en_color.BRIGHT_YELLOW))
        self.assertEqual(combining, term.text_color("e\u0301x", term.en_color.BRIGHT_YELLOW) + " ")
        self.assertEqual(width, 3)

    def test_empty_schema_and_invalid_options(self) -> None:
        self.assertEqual(table.render_table([["data"]], {}), ("", 0))
        self.assertEqual(table.render_table([], {0: ["Name"]}), ("Name", 4))
        self.assertEqual(table.render_table_rows([["data"]], {}), ([], 0))
        self.assertEqual(table.render_table_rows([], {0: ["Name"]}), (["Name"], 4))
        with self.assertRaises(ValueError):
            table.render_table([], {0: ["Name", "raw", None, 0]})
        with self.assertRaises(ValueError):
            table.render_table([], {0: ["Name", "num|no"]})

    def test_row_and_text_outputs_share_widths_colors_and_cell_boundaries(self) -> None:
        def finish(_raw: object, formatted: str) -> str:
            return term.text_color(formatted, term.en_color.BRIGHT_YELLOW)

        data = [["First\nrow", 1.235], ["Second", 2]]
        fields = {0: ["Name", "raw", None, 6], 1: ["Value", "num|2", finish]}
        lines, width = table.render_table_rows(iter(data), fields)
        text, text_width = table.render_table(iter(data), fields)
        self.assertEqual(lines, [
            "Name   | Value",
            "First… | " + finish(None, "1.24") + " ",
            "Second | " + finish(None, "2.00") + " ",
        ])
        self.assertEqual(text, "\n".join(lines))
        self.assertEqual((width, text_width), (14, 14))

    def test_right_alignment_uses_visible_width_for_heading_and_colored_cells(self) -> None:
        def finish(_raw: object, text: str) -> str:
            return term.text_color(text, term.en_color.BRIGHT_YELLOW)

        lines, width = table.render_table_rows(
            [["sd", 5], ["sda", 12345]], {
                0: table.TableField("Disk"),
                1: ["Used", "int", finish, None, "right"],
            },
        )
        self.assertEqual(lines, [
            "Disk |  Used",
            "sd   |     " + finish(5, "5"),
            "sda  | " + finish(12345, "12345"),
        ])
        self.assertEqual(width, 12)
