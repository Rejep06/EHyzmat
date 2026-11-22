"""Active operator probe. No customer documents are used or exposed."""
import json
from hashlib import sha256
from uuid import uuid4

from django.core.management import BaseCommand, CommandError

from hyzmat.integrations.private_files import (
    open_private_file, private_images_enabled, production_file_root,
    remove_private_file, scan_if_configured, write_private_file,
)


class Command(BaseCommand):
    help = "Probe the configured scanner and private volume using harmless temporary bytes."

    def handle(self, *args, **options):
        data = b"Hyzmat harmless private-storage readiness probe.\n"
        checks = {}
        try:
            checks["scanner_explicitly_clean"] = scan_if_configured(data) is True
            checks["postgres_images_enabled"] = private_images_enabled()
            for name in ("kyc", "cv"):
                root = production_file_root(name)
                if root is None:
                    checks[f"{name}_roundtrip"] = False
                    continue
                object_id = uuid4()
                written = False
                try:
                    write_private_file(root, object_id, data)
                    written = True
                    stream = open_private_file(root, object_id, expected_size=len(data),
                        expected_digest=sha256(data).hexdigest(), maximum=1024)
                    checks[f"{name}_roundtrip"] = stream.read() == data
                    stream.close()
                finally:
                    if written:
                        remove_private_file(root, object_id)
        except Exception as error:
            # Do not print provider credentials, absolute storage paths or document contents.
            raise CommandError(f"Private storage probe failed ({type(error).__name__}).") from None
        self.stdout.write(json.dumps(checks, indent=2))
        if not all(checks.values()):
            raise CommandError(("Private storage is not ready. Encryption, AV rejection and "
                 "restore need separate evidence."))
