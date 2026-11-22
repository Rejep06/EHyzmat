"""Source/installer contract checks, not Docker execution or production acceptance."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ServerEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        for name in ("init_server_env.py", ".env.example"):
            shutil.copy(ROOT / "infra/production" / name, self.directory / name)

    def run_init(self, *extra):
        return subprocess.run(
            [sys.executable, str(self.directory / "init_server_env.py"),
             "--domain", "hyzmat.example.com", *extra], capture_output=True, text=True,
        )

    def test_requires_explicit_risk_acknowledgement(self):
        result = self.run_init()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.directory / ".env").exists())

    def test_distinct_private_secrets_and_no_overwrite(self):
        result = self.run_init("--ack-manual-sms-risk")
        self.assertEqual(result.returncode, 0, result.stderr)
        path = self.directory / ".env"
        original = path.read_bytes()
        values = dict(line.split("=", 1) for line in original.decode().splitlines()
                      if "=" in line and not line.startswith("#"))
        names = ("SECRET_KEY", "ADMIN_MFA_KEY", "DB_BOOTSTRAP_PASSWORD", "DB_OWNER_PASSWORD",
                 "DB_APP_PASSWORD", "REDIS_PASSWORD", "GEOCODER_PASSWORD")
        secrets = [values["HYZMAT_" + name] for name in names]
        self.assertEqual(len(set(secrets)), len(names))
        self.assertTrue(all(re.fullmatch("[a-f0-9]{64}", value) for value in secrets))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(values["HYZMAT_PAYMENT_BACKEND"], "disabled")
        self.assertEqual(values["HYZMAT_INSURANCE_BACKEND"], "disabled")
        self.assertEqual(values["HYZMAT_SMS_BACKEND"], "manual_operator")
        self.assertTrue(all(secret not in result.stdout + result.stderr for secret in secrets))
        self.assertNotEqual(self.run_init("--ack-manual-sms-risk").returncode, 0)
        self.assertEqual(path.read_bytes(), original)

    def test_rejects_shell_characters_in_data_path(self):
        result = self.run_init("--ack-manual-sms-risk", "--data-root", "/srv/$(touch-payload)")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.directory / ".env").exists())


class AdditiveContractTests(unittest.TestCase):
    def test_new_endpoints_documented_with_private_one_time_reveal(self):
        spec = json.loads((ROOT / "contracts/launch-openapi.json").read_text())
        self.assertEqual(len(spec["paths"]), 7)
        schemas = spec["components"]["schemas"]
        self.assertNotIn("code", schemas["SmsQueueItem"]["properties"])
        self.assertIn("code", schemas["SmsReveal"]["properties"])
        self.assertEqual(schemas["SmsRevealInput"]["properties"]["phone_confirmed"]["enum"], [True])
        ops = [operation for path in spec["paths"].values() for method, operation in path.items()
               if method in {"get", "post"}]
        self.assertEqual(len({operation["operationId"] for operation in ops}), 7)
        self.assertTrue(all("default" in operation["responses"] for operation in ops))

    def test_stage12_fixture_uses_actual_scope_fields_and_owner_for_billing(self):
        source = (ROOT / "admin/tests/integration/seed_stage12.py").read_text()
        self.assertIn("get_or_create(region_id=None, category_id=None)", source)
        self.assertIn('Role.SUPER_ADMIN if label == "stage12_free"', source)
        self.assertIn('startswith("hyzmat_admin_e2e")', source)


if __name__ == "__main__":
    unittest.main()
