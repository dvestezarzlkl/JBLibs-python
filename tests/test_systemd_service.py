from __future__ import annotations

import subprocess
import unittest
from unittest.mock import patch

from libs.JBLibs import helper as jblibs_helper

# systemdService has a legacy import-time localization hook that expects the
# full SysApps logging/config bootstrap. Unit tests isolate the systemd API
# rather than changing that established lifecycle.
with patch.object(jblibs_helper, "loadLng", return_value=None):
    from libs.JBLibs.systemdService import c_service, c_unit, c_unit_status


def status(active_state: str) -> c_unit_status:
    value = c_unit_status()
    value.ActiveState = active_state
    return value


def unit() -> c_unit:
    value = object.__new__(c_unit)
    value.ok = True
    value.fullName = "demo.service"
    return value


class SystemdListUnitsTests(unittest.TestCase):
    def test_list_units_preserves_multiword_descriptions(self) -> None:
        completed = subprocess.CompletedProcess(
            ["systemctl", "list-units", "--plain", "--all", "openvpn*.service"],
            0,
            "UNIT                   LOAD   ACTIVE SUB     DESCRIPTION\n"
            "openvpn.service        loaded active exited  OpenVPN service\n"
            "openvpn@dev.service    loaded active running OpenVPN connection to dev\n"
            "\n2 loaded units listed.\n",
            "",
        )
        with patch("libs.JBLibs.systemdService.subprocess.run", return_value=completed):
            aggregate, client = c_unit.s_units("openvpn*.service")

        self.assertEqual(aggregate.unit, "openvpn.service")
        self.assertEqual(aggregate.description, "OpenVPN service")
        self.assertEqual(client.unit, "openvpn@dev.service")
        self.assertEqual((client.load, client.active, client.sub), ("loaded", "active", "running"))
        self.assertEqual(client.description, "OpenVPN connection to dev")


class SystemdResetFailedTests(unittest.TestCase):
    def test_explicit_dotted_service_name_keeps_its_suffix(self):
        with patch("libs.JBLibs.systemdService.haveSystemd", return_value=True):
            target = c_service("php8.2-fpm.service")
            self.assertEqual(target.fullName, "php8.2-fpm.service")
            with self.assertRaises(ValueError):
                c_service("php8.2-fpm.timer")

    def test_non_failed_unit_is_already_converged(self):
        target = unit()
        with patch.object(target, "status", return_value=status("inactive")), patch(
            "libs.JBLibs.systemdService.subprocess.run"
        ) as run:
            self.assertTrue(target.resetFailed())
        run.assert_not_called()

    def test_failed_unit_resets_and_verifies_readback(self):
        target = unit()
        completed = subprocess.CompletedProcess(
            ["systemctl", "reset-failed", "demo.service"],
            0,
            "",
            "",
        )
        with patch.object(
            target,
            "status",
            side_effect=(status("failed"), status("inactive")),
        ), patch(
            "libs.JBLibs.systemdService.subprocess.run",
            return_value=completed,
        ) as run:
            self.assertTrue(target.resetFailed())

        run.assert_called_once_with(
            ["systemctl", "reset-failed", "demo.service"],
            capture_output=True,
            text=True,
        )

    def test_command_failure_fails_closed(self):
        target = unit()
        completed = subprocess.CompletedProcess(
            ["systemctl", "reset-failed", "demo.service"],
            1,
            "",
            "failed",
        )
        with patch.object(target, "status", return_value=status("failed")), patch(
            "libs.JBLibs.systemdService.subprocess.run",
            return_value=completed,
        ):
            self.assertFalse(target.resetFailed())

    def test_failed_readback_after_success_fails_closed(self):
        target = unit()
        completed = subprocess.CompletedProcess(
            ["systemctl", "reset-failed", "demo.service"],
            0,
            "",
            "",
        )
        with patch.object(
            target,
            "status",
            side_effect=(status("failed"), status("failed")),
        ), patch(
            "libs.JBLibs.systemdService.subprocess.run",
            return_value=completed,
        ):
            self.assertFalse(target.resetFailed())

    def test_invalid_unit_adapter_state_fails_closed(self):
        target = unit()
        target.ok = False
        self.assertFalse(target.resetFailed())

        target.ok = True
        with patch.object(target, "status", return_value=None):
            self.assertFalse(target.resetFailed())


if __name__ == "__main__":
    unittest.main()
