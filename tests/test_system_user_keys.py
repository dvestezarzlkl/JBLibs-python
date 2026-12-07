from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from libs.JBLibs import systemUserManager as user_manager


PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestPayload root@example"


class SystemUserAuthorizedKeyPathTests(unittest.TestCase):
    def test_add_key_uses_resolved_user_home_for_authorized_keys(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            home = Path(temp_dir) / "root-home"
            manager = home / ".ssh" / "sshManager"
            manager.mkdir(parents=True)
            public_path = manager / "imported.pub"
            public_path.write_text(PUBLIC_KEY + "\n", encoding="utf-8")
            authorized = home / ".ssh" / "authorized_keys"
            authorized.write_text("", encoding="utf-8")

            with (
                patch.object(user_manager.sshMng, "checkKeyIncluded", return_value=False),
                patch.object(
                    user_manager.sshMng,
                    "getDirPath_sshManager",
                    return_value=str(manager),
                ),
                patch.object(
                    user_manager.sshMng,
                    "getFilePath_auth",
                    return_value=str(authorized),
                ) as auth_path,
                patch.object(user_manager, "anyKey"),
            ):
                error = user_manager.sshMng.addKey("root", "imported")

            self.assertIsNone(error)
            auth_path.assert_called_once_with("root")
            self.assertEqual(
                authorized.read_text(encoding="utf-8"),
                PUBLIC_KEY + "\n",
            )


if __name__ == "__main__":
    unittest.main()
