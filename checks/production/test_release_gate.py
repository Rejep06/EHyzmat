import hashlib
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[2] / "infra/production/release_gate.py"
spec = importlib.util.spec_from_file_location("release_gate", path)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text('{"release":"test"}')
        self.evidence = self.root / "evidence.json"
        self.report = self.root / "report.txt"
        self.report.write_text("Synthetic test evidence. Not a real launch approval.")
        self.now = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
        self.data = {"release_manifest_sha256": gate.digest(self.manifest), "checks": {name: {
            "status": "PASS", "reviewer": "test reviewer", "reviewed_at": self.now.isoformat(),
            "evidence_file": "report.txt", "sha256": gate.digest(self.report)} for name in gate.REQUIRED}}

    def run_gate(self):
        self.evidence.write_text(json.dumps(self.data))
        return gate.validate(self.manifest, self.evidence, self.now)

    def test_complete_fixture_passes_structure_only(self):
        self.assertEqual(self.run_gate(), [])

    def test_unreviewed_gate_fails(self):
        self.data["checks"][gate.REQUIRED[0]]["status"] = "NOT_RUN"
        self.assertTrue(self.run_gate())

    def test_other_release_rejected(self):
        self.manifest.write_text("Different code release")
        self.assertTrue(self.run_gate())

    def test_evidence_tampering_rejected(self):
        self.report.write_text("Changed report contents that invalidate its hash")
        self.assertTrue(self.run_gate())

    def test_path_escape_rejected(self):
        self.data["checks"][gate.REQUIRED[0]]["evidence_file"] = "../report.txt"
        self.assertTrue(self.run_gate())

    def test_stale_or_future_review_rejected(self):
        for delta in (timedelta(days=-31), timedelta(seconds=1)):
            self.data["checks"][gate.REQUIRED[0]]["reviewed_at"] = (self.now + delta).isoformat()
            self.assertTrue(self.run_gate())

    def test_missing_check_fails(self):
        del self.data["checks"][gate.REQUIRED[0]]
        self.assertTrue(self.run_gate())


if __name__ == "__main__":
    unittest.main()
