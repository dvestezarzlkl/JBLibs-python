from __future__ import annotations

import base64
import unittest

from desired_state import (
    Change,
    ChangeRisk,
    DesiredStateHandlerError,
    DesiredStateResourceError,
    DesiredStateValidationError,
    HandlerRegistry,
    Planner,
    ResourceEncoding,
    TargetKind,
    parse_document,
    parse_legacy,
)


class _UserHandler:
    capability = "user"

    def plan(self, operation, *, context, resources):
        before = context.facts.get(("user", operation.subject))
        after = dict(operation.params)
        return (
            Change(
                operation_id=operation.operation_id,
                capability=operation.capability,
                action=operation.action,
                subject=operation.subject,
                before=before,
                after=after,
                risk=ChangeRisk.GUARDED,
                reason="test user plan",
                changed=before != after,
            ),
        )


class DesiredStateParserTests(unittest.TestCase):
    def _document(self):
        return {
            "format": "jb-desired-state",
            "version": 1,
            "metadata": {"name": "admin baseline"},
            "targets": [
                {
                    "selectors": [
                        {"kind": "device", "value": "host-a"},
                        {"kind": "regex", "value": "^vpn-", "flags": "i"},
                    ],
                    "operations": [
                        {
                            "id": "admin.ensure",
                            "capability": "user",
                            "action": "ensure",
                            "subject": "dvestezar",
                            "params": {"groups": ["sudo"]},
                        }
                    ],
                }
            ],
            "resources": {
                "public-key": {
                    "encoding": "text",
                    "value": "ssh-ed25519 AAAATEST comment",
                    "media_type": "application/x-openssh-public-key",
                },
                "blob": {
                    "encoding": "base64",
                    "value": base64.b64encode(b"hello").decode("ascii"),
                },
                "vault-secret": {
                    "encoding": "reference",
                    "value": "vault://identity/totp/dvestezar",
                },
            },
        }

    def test_parse_typed_document_and_match_targets(self):
        document = parse_document(self._document(), source="test.json")
        self.assertEqual(document.format_name, "jb-desired-state")
        self.assertEqual(document.version, 1)
        self.assertEqual(document.operations_for("host-a")[0].operation_id, "admin.ensure")
        self.assertEqual(document.operations_for("VPN-01")[0].operation_id, "admin.ensure")
        self.assertEqual(document.operations_for("other"), ())
        self.assertEqual(
            document.resources.get("blob").as_bytes(),
            b"hello",
        )
        self.assertEqual(
            document.resources.get("vault-secret").reference,
            "vault://identity/totp/dvestezar",
        )
        with self.assertRaises(DesiredStateResourceError):
            document.resources.get("vault-secret").as_bytes()

    def test_reject_duplicate_operation_id(self):
        raw = self._document()
        raw["targets"].append(
            {
                "selectors": [{"kind": "all"}],
                "operations": [dict(raw["targets"][0]["operations"][0])],
            }
        )
        with self.assertRaises(DesiredStateValidationError):
            parse_document(raw)

    def test_reject_unknown_document_field(self):
        raw = self._document()
        raw["shell"] = "rm -rf /"
        with self.assertRaises(DesiredStateValidationError):
            parse_document(raw)

    def test_reject_invalid_inline_base64(self):
        raw = self._document()
        raw["resources"]["blob"]["value"] = "not base64***"
        with self.assertRaises(DesiredStateResourceError):
            parse_document(raw)


class LegacyDesiredStateTests(unittest.TestCase):
    def test_parse_historical_targets_instructions_and_resources(self):
        payload = base64.b64encode(b"ssh-ed25519 AAAATEST").decode("ascii")
        document = parse_legacy(
            "\n".join(
                [
                    "# legacy cfg_agent_executor sample",
                    "*a",
                    "=u root",
                    "+ssh ssh_key_pc1",
                    "",
                    "**zlkl_sun_5433677",
                    "=u jen_testy",
                    "+g g_key_kiosk",
                    "",
                    "??/_sun_/i",
                    "=d /tmp/demo",
                    "!d cache",
                    "",
                    "__res__",
                    f"ssh_key_pc1 {payload}",
                ]
            ),
            source="legacy.conf",
        )
        self.assertEqual(len(document.targets), 3)
        self.assertEqual(document.targets[0].selector.kind, TargetKind.ALL)
        self.assertEqual(document.targets[1].selector.value, "zlkl_sun_5433677")
        self.assertTrue(document.targets[2].selector.matches("ZLKL_SUN_1"))
        self.assertEqual(document.targets[0].instructions[0].opcode, "=u")
        self.assertEqual(document.targets[0].instructions[1].arguments, ("ssh_key_pc1",))
        self.assertEqual(document.resources["ssh_key_pc1"].data, b"ssh-ed25519 AAAATEST")

    def test_legacy_instruction_outside_target_is_rejected(self):
        with self.assertRaises(DesiredStateValidationError):
            parse_legacy("=u root\n")


class DesiredStatePlannerTests(unittest.TestCase):
    def _document(self):
        return parse_document(
            {
                "format": "jb-desired-state",
                "version": 1,
                "targets": [
                    {
                        "selectors": [{"kind": "device", "value": "host-a"}],
                        "operations": [
                            {
                                "id": "admin.ensure",
                                "capability": "user",
                                "action": "ensure",
                                "subject": "dvestezar",
                                "params": {"groups": ["sudo"]},
                            }
                        ],
                    }
                ],
            }
        )

    def test_plan_routes_operation_to_registered_handler(self):
        registry = HandlerRegistry()
        registry.register(_UserHandler())
        plan = Planner(registry).plan(
            self._document(),
            device_id="host-a",
            facts={("user", "dvestezar"): {"groups": ["users"]}},
        )
        self.assertTrue(plan.has_changes)
        self.assertTrue(plan.guarded)
        self.assertEqual(plan.changes[0].risk, ChangeRisk.GUARDED)
        self.assertEqual(plan.changes[0].subject, "dvestezar")

    def test_unknown_capability_fails_closed(self):
        with self.assertRaises(DesiredStateHandlerError):
            Planner(HandlerRegistry()).plan(
                self._document(),
                device_id="host-a",
            )

    def test_non_matching_device_produces_empty_plan(self):
        registry = HandlerRegistry()
        registry.register(_UserHandler())
        plan = Planner(registry).plan(
            self._document(),
            device_id="host-b",
        )
        self.assertFalse(plan.has_changes)
        self.assertEqual(plan.operations, ())
        self.assertEqual(plan.changes, ())

    def test_duplicate_handler_registration_is_rejected(self):
        registry = HandlerRegistry()
        registry.register(_UserHandler())
        with self.assertRaises(DesiredStateHandlerError):
            registry.register(_UserHandler())


if __name__ == "__main__":
    unittest.main()
