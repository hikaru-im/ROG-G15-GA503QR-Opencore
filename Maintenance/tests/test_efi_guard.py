import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "efi_guard.py"
SPEC = importlib.util.spec_from_file_location("efi_guard", MODULE_PATH)
efi_guard = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(efi_guard)


class EFIGuardTests(unittest.TestCase):
    def setUp(self):
        self.policy = {
            "schema": 1,
            "esp_partition_uuid": "12345678-1234-4234-8234-123456789ABC",
            "opencore_version": "1.0.7",
            "ignore_names": [".DS_Store"],
            "ignore_prefixes": ["._"],
        }

    def make_efi(self, root: Path) -> Path:
        efi = root / "EFI"
        (efi / "OC").mkdir(parents=True)
        (efi / "BOOT").mkdir(parents=True)
        (efi / "OC" / "config.plist").write_bytes(b"config")
        (efi / "BOOT" / "BOOTx64.efi").write_bytes(b"boot")
        return efi

    def test_manifest_and_copy_ignore_only_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.make_efi(root / "source")
            (source / ".DS_Store").write_bytes(b"metadata")
            (source / "OC" / "._config.plist").write_bytes(b"metadata")
            destination = root / "copy" / "EFI"
            efi_guard.copy_payload(source, destination, self.policy)
            manifest = efi_guard.file_manifest(destination, self.policy)
            self.assertEqual(set(manifest), {"BOOT/BOOTx64.efi", "OC/config.plist"})
            self.assertFalse((destination / ".DS_Store").exists())
            self.assertFalse((destination / "OC" / "._config.plist").exists())

    def test_exact_delta_requires_every_declared_change(self):
        before = {"OC/config.plist": "old", "BOOT/BOOTx64.efi": "same"}
        after = {
            "OC/config.plist": "new",
            "BOOT/BOOTx64.efi": "same",
            "OC/Kexts/New.kext/Contents/Info.plist": "added",
        }
        delta = efi_guard.exact_delta(before, after)
        efi_guard.enforce_delta(delta, {
            "added": ["OC/Kexts/New.kext/**"],
            "removed": [],
            "changed": ["OC/config.plist"],
        })
        with self.assertRaises(efi_guard.GuardError):
            efi_guard.enforce_delta(delta, {
                "added": [],
                "removed": [],
                "changed": ["OC/config.plist"],
            })
        with self.assertRaises(efi_guard.GuardError):
            efi_guard.enforce_delta(delta, {
                "added": ["OC/Kexts/New.kext/**", "OC/ACPI/Expected.aml"],
                "removed": [],
                "changed": ["OC/config.plist"],
            })

    def test_windows_recovery_has_identity_hash_and_safe_rollback(self):
        files = efi_guard.windows_recovery_files(
            "test-package", self.policy["esp_partition_uuid"], 2, "a" * 64)
        powershell = files["Restore.ps1"].decode("utf-8-sig")
        self.assertIn(self.policy["esp_partition_uuid"], powershell)
        self.assertIn("[string]$EspDriveLetter", powershell)
        self.assertIn('$EspRoot = -join @($DriveLetter, ":\\")', powershell)
        self.assertIn("Get-FileHash", powershell)
        self.assertIn("$CreatedTarget", powershell)
        self.assertIn("$CreatedTarget = $false", powershell)
        self.assertIn("$CreatedTarget = $true", powershell)
        self.assertIn("$MovedCurrent", powershell)
        self.assertIn("Original EFI restored after failure", powershell)
        self.assertIn("No reboot was performed", powershell)
        self.assertIn("RESTORE.cmd", files)

    def test_recovery_package_round_trip_without_macos_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.make_efi(root / "source")
            package = root / "GA503QR-EFI-Recovery-test"
            manifest = efi_guard.create_windows_package(
                source, package, self.policy, "2026-09-16T00:00:00+08:00",
                validate_config=False)
            result = efi_guard.verify_recovery_package(
                package, self.policy, validate_config=False)
            self.assertEqual(result["result"], "PASS")
            self.assertEqual(result["file_count"], 2)
            self.assertEqual(manifest["files"],
                             efi_guard.file_manifest(package / "Backup" / "EFI", self.policy))
            self.assertFalse(any(path.name.startswith("._") for path in package.rglob("*")))

    def test_windows_invalid_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            efi = self.make_efi(root)
            (efi / "OC" / "bad:name").write_bytes(b"bad")
            with self.assertRaises(efi_guard.GuardError):
                efi_guard.file_manifest(efi, self.policy)


if __name__ == "__main__":
    unittest.main()
