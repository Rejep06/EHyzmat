import socket
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase, override_settings

from hyzmat.core.errors import DomainError
from hyzmat.integrations.private_files import (
    open_private_file,
    scan_if_configured,
    write_private_file,
)


@override_settings(
    ENVIRONMENT="test",
    HYZMAT_PRIVATE_FILES_CLAMD_SOCKET=None,
    HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT=None,
    HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET=Path("/tmp/clamd.sock"),
)
class ScannerProtocolTests(SimpleTestCase):
    def exchange(self, response, *, evidence=True):
        payload = b"bounded scanner transport data" * 5000
        with patch("hyzmat.integrations.private_files.socket.socket") as socket_factory:
            stream = socket_factory.return_value.__enter__.return_value
            stream.recv.side_effect = [response[:5], response[5:], b""]
            try:
                return scan_if_configured(payload, evidence=evidence)
            finally:
                socket_factory.assert_called_once_with(socket.AF_UNIX, socket.SOCK_STREAM)
                stream.connect.assert_called_once_with("/tmp/clamd.sock")
                frames = [call.args[0] for call in stream.sendall.call_args_list]
                self.assertEqual(frames[0], b"zINSTREAM\0")
                self.assertEqual(frames[-1], b"\0" * 4)
                for frame in frames[1:-1]:
                    length = struct.unpack("!I", frame[:4])[0]
                    self.assertLessEqual(length, 64 * 1024)
                    self.assertEqual(length, len(frame) - 4)
                self.assertEqual(b"".join(frame[4:] for frame in frames[1:-1]), payload)

    def test_stream_scanner_exact_clean_response(self):
        self.assertTrue(self.exchange(b"stream: OK\0"))

    def test_rejected_or_unknown_result_fails_closed(self):
        with self.assertRaises(DomainError) as rejected:
            self.exchange(b"stream: Some.Malware FOUND\0")
        self.assertEqual(rejected.exception.error_code, "EVIDENCE_FILE_REJECTED")
        for result in (b"stream: Scanner limit ERROR\0", b"stream: OK", b"stream: OK\0extra"):
            with self.subTest(result=result), self.assertRaises(DomainError) as unavailable:
                self.exchange(result)
            self.assertEqual(unavailable.exception.error_code, "PROVIDER_UNAVAILABLE")

    @override_settings(HYZMAT_PRIVATE_FILES_CLAMD_SOCKET=Path("/tmp/clamd.sock"))
    def test_general_rejection_has_no_scanner_details(self):
        with self.assertRaises(DomainError) as rejected:
            self.exchange(b"stream: Signature.Name FOUND\0", evidence=False)
        self.assertEqual(rejected.exception.error_code, "FILE_REJECTED")
        self.assertNotIn("Signature.Name", str(rejected.exception))

    @override_settings(HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT=3310)
    def test_loopback_scanner_precedes_old_socket_and_does_not_fail_open_on_timeout(self):
        with patch("hyzmat.integrations.private_files.socket.socket") as socket_factory:
            stream = socket_factory.return_value.__enter__.return_value
            stream.recv.side_effect = TimeoutError("No response")
            with self.assertRaises(DomainError) as error:
                scan_if_configured(b"safe fixture", evidence=True)
        socket_factory.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
        stream.connect.assert_called_once_with(("127.0.0.1", 3310))
        self.assertEqual(error.exception.error_code, "PROVIDER_UNAVAILABLE")

    def test_no_scanner_means_explicit_test_bypass_or_failure(self):
        self.assertFalse(scan_if_configured(b"safe fixture"))
        with self.settings(ENVIRONMENT="production"), self.assertRaises(DomainError) as error:
            scan_if_configured(b"safe fixture")
        self.assertEqual(error.exception.error_code, "PROVIDER_UNAVAILABLE")

    def test_local_store_rejects_symlink_and_existing_unverified_file(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            object_id = uuid4()
            target = root / "separate-file"
            target.write_bytes(b"other data")
            (root / str(object_id)).symlink_to(target)
            with self.assertRaises(OSError):
                write_private_file(root, object_id, b"overwritten")
            with self.assertRaises(OSError):
                open_private_file(
                    root, object_id, expected_size=10, expected_digest="", maximum=1024
                )
            self.assertEqual(target.read_bytes(), b"other data")
