from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "_jblibs_ip_cidr_testpkg"

if PACKAGE_NAME not in sys.modules:
    package = types.ModuleType(PACKAGE_NAME)
    package.__path__ = [str(ROOT)]
    package.__package__ = PACKAGE_NAME
    sys.modules[PACKAGE_NAME] = package

input_module = importlib.import_module(f"{PACKAGE_NAME}.input")


class IpCidrInputTests(unittest.TestCase):
    def _choice(self, action: str, data=None):
        payload = data if data is not None else (action, None)
        item = input_module.select_item(action, data=payload)
        return input_module.selectReturn(item, 80)

    def test_normalize_ip_cidr(self):
        self.assertEqual(input_module.normalize_ip_cidr("192.0.2.10"), "192.0.2.10/32")
        self.assertEqual(input_module.normalize_ip_cidr("192.0.2.19/24"), "192.0.2.0/24")
        self.assertEqual(input_module.normalize_ip_cidr("2001:db8::1"), "2001:db8::1/128")
        with self.assertRaises(ValueError):
            input_module.normalize_ip_cidr("not-an-address")

    def test_editor_adds_normalizes_and_saves(self):
        with (
            patch.object(
                input_module,
                "select",
                side_effect=[
                    self._choice("add"),
                    self._choice("save"),
                ],
            ),
            patch.object(input_module, "get_input", return_value="85.163.235.10"),
        ):
            result = input_module.edit_ip_cidr_list((), allowEmpty=False)

        self.assertEqual(result, ("85.163.235.10/32",))

    def test_editor_deletes_one_item_then_saves(self):
        delete_target = input_module.selectReturn(
            input_module.select_item("192.0.2.0/24", data=0),
            80,
        )
        with patch.object(
            input_module,
            "select",
            side_effect=[
                self._choice("delete"),
                delete_target,
                self._choice("save"),
            ],
        ):
            result = input_module.edit_ip_cidr_list(
                ("192.0.2.0/24", "198.51.100.0/24"),
                allowEmpty=False,
            )

        self.assertEqual(result, ("198.51.100.0/24",))

    def test_editor_cancel_returns_none_without_persisting(self):
        cancelled = input_module.selectReturn(None, 80)
        with patch.object(input_module, "select", return_value=cancelled):
            result = input_module.edit_ip_cidr_list(("192.0.2.0/24",))
        self.assertIsNone(result)

    def test_editor_deduplicates_initial_values(self):
        with patch.object(
            input_module,
            "select",
            return_value=self._choice("save"),
        ):
            result = input_module.edit_ip_cidr_list(
                ("192.0.2.1/24", "192.0.2.0/24"),
            )
        self.assertEqual(result, ("192.0.2.0/24",))


if __name__ == "__main__":
    unittest.main()
