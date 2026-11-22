import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from hyzmat.integrations.secure_volume import private_namespace


class VolumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)

    def test_private_namespaces(self):
        for name in ("kyc", "cv"):
            path = private_namespace(self.root, name)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            self.assertEqual(private_namespace(self.root, name), path)

    def test_missing_mount_not_created(self):
        path = self.root / "missing"
        with self.assertRaises(OSError):
            private_namespace(path, "kyc")
        self.assertFalse(path.exists())

    def test_public_permissions_rejected(self):
        for mode in (0o755, 0o770, 0o777):
            self.root.chmod(mode)
            with self.subTest(mode=mode), self.assertRaises(OSError):
                private_namespace(self.root, "kyc")
        self.root.chmod(0o700)

    def test_symlink_root_rejected(self):
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            private_namespace(alias, "kyc")

    def test_symlink_namespace_rejected(self):
        (self.root / "cv").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            private_namespace(self.root, "cv")

    def test_existing_public_child_rejected(self):
        (self.root / "kyc").mkdir(mode=0o755)
        with self.assertRaises(OSError):
            private_namespace(self.root, "kyc")

    def test_wrong_owner_rejected(self):
        with patch("hyzmat.integrations.secure_volume.os.getuid", return_value=os.getuid() + 1):
            with self.assertRaises(OSError):
                private_namespace(self.root, "kyc")

    def test_namespace_and_relative_path_rejected(self):
        for name in ("../kyc", "", "photo", "/etc", "cv/../../"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                private_namespace(self.root, name)
        with self.assertRaises(ValueError):
            private_namespace(Path("relative"), "cv")


if __name__ == "__main__":
    unittest.main()
