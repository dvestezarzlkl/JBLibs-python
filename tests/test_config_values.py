from __future__ import annotations

import configparser
import importlib
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_jblibs_config_tests"
package = ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package
helper = importlib.import_module(f"{PACKAGE}.helper")


class ConfigValuesTests(unittest.TestCase):
    def test_snapshot_matches_the_actual_ini_writer(self) -> None:
        config = ModuleType("fixture")
        config.VERSION = "ignored"
        config.MAIN_TITLE = "ignored"
        config._cache = "ignored"
        config.runtime = "ignored"
        config.ENABLED = True
        config.COUNT = 2
        config.EMPTY = None
        config.TEXT = "fixture"
        config.ACTION = lambda: None
        expected = {"ENABLED": "true", "COUNT": "2", "EMPTY": "null", "TEXT": '"fixture"'}
        self.assertEqual(helper.config_values(config), expected)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.ini"
            with patch.object(helper, "getConfigPath", return_value=path), patch.object(helper, "getMyLog"):
                helper.save_config(config)
            parser = configparser.ConfigParser()
            parser.optionxform = str
            parser.read(path)
            self.assertEqual(dict(parser["globals"]), expected)
