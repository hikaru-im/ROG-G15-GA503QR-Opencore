#!/usr/bin/env python3
"""Create and verify GA503QR EFI recovery points without modifying EFI contents.

The tool treats the project EFI and the mounted FAT32 ESP as two copies of one
boot state. It validates both, creates byte-only recovery copies, and enforces
an explicit allow-list when a before/after EFI change is reviewed.
"""

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY = Path(__file__).with_name("efi-policy.json")
WINDOWS_INVALID_CHARS = set('<>:"|?*')


class GuardError(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise GuardError(message)


def load_policy(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    require(data.get("schema") == 1, "unsupported efi-policy.json schema")
    required = [
        "project_efi",
        "backup_root",
        "esp_mount",
        "esp_partition_uuid",
        "esp_filesystem",
        "opencore_version",
        "ocvalidate",
        "windows_recovery_prefix",
    ]
    missing = [key for key in required if not data.get(key)]
    require(not missing, "policy is missing fields: " + ", ".join(missing))
    return data


def project_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def ignored_relative(path: Path, policy: Mapping[str, Any]) -> bool:
    names = set(policy.get("ignore_names", []))
    prefixes = tuple(policy.get("ignore_prefixes", []))
    return any(part in names or part.startswith(prefixes) for part in path.parts)


def validate_windows_path(path: Path) -> None:
    for part in path.parts:
        require(not any(char in part for char in WINDOWS_INVALID_CHARS),
                "path is not Windows/FAT safe: " + path.as_posix())
        require(not part.endswith(" ") and not part.endswith("."),
                "path is not Windows/FAT safe: " + path.as_posix())
    require(len(path.as_posix()) <= 240,
            "relative path exceeds the conservative Windows limit: " + path.as_posix())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_payload_files(root: Path, policy: Mapping[str, Any]) -> Iterable[Tuple[Path, Path]]:
    require(root.is_dir(), "EFI directory does not exist: " + str(root))
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ignored_relative(relative, policy):
            continue
        require(not path.is_symlink(), "EFI payload must not contain symlinks: " + str(path))
        if path.is_file():
            validate_windows_path(relative)
            yield relative, path
        elif not path.is_dir():
            raise GuardError("unsupported EFI filesystem entry: " + str(path))


def file_manifest(root: Path, policy: Mapping[str, Any]) -> Dict[str, str]:
    return {relative.as_posix(): sha256_file(path)
            for relative, path in iter_payload_files(root, policy)}


def payload_size(root: Path, policy: Mapping[str, Any]) -> int:
    return sum(path.stat().st_size for _, path in iter_payload_files(root, policy))


def copy_payload(source: Path, destination: Path, policy: Mapping[str, Any]) -> None:
    require(not destination.exists(), "destination already exists: " + str(destination))
    destination.mkdir(parents=True)
    for relative, source_file in iter_payload_files(source, policy):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with source_file.open("rb") as inp, target.open("wb") as out:
            shutil.copyfileobj(inp, out, 1024 * 1024)
    source_manifest = file_manifest(source, policy)
    copied_manifest = file_manifest(destination, policy)
    require(copied_manifest == source_manifest,
            "copied EFI payload does not match its source: " + str(destination))


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temp), str(path))
    finally:
        if temp.exists():
            temp.unlink()


def run_command(arguments: Sequence[str]) -> str:
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, check=False)
    require(result.returncode == 0,
            "command failed: {}\n{}".format(" ".join(arguments), result.stdout.rstrip()))
    return result.stdout


def enabled(entry: Mapping[str, Any]) -> bool:
    return bool(entry.get("Enabled", True))


def check_reference(root: Path, relative: str, description: str) -> None:
    require(relative != "", description + " has an empty path")
    require((root / relative).exists(), "enabled {} is missing: {}".format(description, relative))


def validate_enabled_references(efi: Path, config: Mapping[str, Any]) -> int:
    count = 0
    seen: Set[Tuple[str, str]] = set()

    for entry in config.get("ACPI", {}).get("Add", []):
        if enabled(entry):
            value = str(entry.get("Path", ""))
            check_reference(efi / "OC" / "ACPI", value, "ACPI/Add entry")
            require(("ACPI/Add", value) not in seen, "duplicate enabled ACPI/Add path: " + value)
            seen.add(("ACPI/Add", value))
            count += 1

    for entry in config.get("Kernel", {}).get("Add", []):
        if not enabled(entry):
            continue
        bundle_value = str(entry.get("BundlePath", ""))
        check_reference(efi / "OC" / "Kexts", bundle_value, "Kernel/Add bundle")
        bundle = efi / "OC" / "Kexts" / bundle_value
        plist_value = str(entry.get("PlistPath", ""))
        executable_value = str(entry.get("ExecutablePath", ""))
        if plist_value:
            check_reference(bundle, plist_value, "Kernel/Add PlistPath")
        if executable_value:
            check_reference(bundle, executable_value, "Kernel/Add ExecutablePath")
        require(("Kernel/Add", bundle_value) not in seen,
                "duplicate enabled Kernel/Add bundle: " + bundle_value)
        seen.add(("Kernel/Add", bundle_value))
        count += 1

    for entry in config.get("Misc", {}).get("Tools", []):
        if enabled(entry):
            value = str(entry.get("Path", ""))
            check_reference(efi / "OC" / "Tools", value, "Misc/Tools entry")
            count += 1

    for entry in config.get("UEFI", {}).get("Drivers", []):
        if isinstance(entry, str):
            value = entry
            is_enabled = True
        else:
            value = str(entry.get("Path", ""))
            is_enabled = enabled(entry)
        if is_enabled:
            check_reference(efi / "OC" / "Drivers", value, "UEFI/Drivers entry")
            count += 1

    return count


def validate_efi(efi: Path, policy: Mapping[str, Any]) -> Dict[str, Any]:
    config_path = efi / "OC" / "config.plist"
    require(config_path.is_file(), "missing OpenCore config: " + str(config_path))
    plutil_output = run_command(["/usr/bin/plutil", "-lint", str(config_path)])
    with config_path.open("rb") as handle:
        config = plistlib.load(handle)
    reference_count = validate_enabled_references(efi, config)
    validator = project_path(str(policy["ocvalidate"]))
    require(validator.is_file() and os.access(str(validator), os.X_OK),
            "ocvalidate is missing or not executable: " + str(validator))
    ocvalidate_output = run_command([str(validator), str(config_path)])
    manifest = file_manifest(efi, policy)
    return {
        "efi": str(efi),
        "file_count": len(manifest),
        "config_sha256": manifest["OC/config.plist"],
        "enabled_reference_count": reference_count,
        "plutil": plutil_output.strip(),
        "ocvalidate_version": str(policy["opencore_version"]),
        "ocvalidate": ocvalidate_output.strip(),
    }


def live_esp_info(esp_mount: Path, policy: Mapping[str, Any]) -> Dict[str, Any]:
    output = subprocess.check_output(["/usr/sbin/diskutil", "info", "-plist", str(esp_mount)])
    info = plistlib.loads(output)
    expected_uuid = str(policy["esp_partition_uuid"]).upper()
    actual_uuid = str(info.get("DiskUUID", "")).upper()
    require(actual_uuid == expected_uuid,
            "wrong ESP partition UUID: expected {}, got {}".format(expected_uuid, actual_uuid))
    require(str(info.get("Content", "")).upper() == "EFI", "target partition is not an EFI partition")
    require(info.get("FilesystemType") == policy["esp_filesystem"],
            "ESP filesystem is not {}".format(policy["esp_filesystem"]))
    require(bool(info.get("Writable")) and bool(info.get("WritableVolume")), "ESP is not writable")
    require(Path(str(info.get("MountPoint", ""))) == esp_mount, "ESP mount point does not match policy")
    return {
        "device": info.get("DeviceIdentifier"),
        "disk_uuid": actual_uuid,
        "filesystem": info.get("FilesystemName"),
        "mount_point": info.get("MountPoint"),
        "free_space": info.get("FreeSpace"),
    }


def exact_delta(before: Mapping[str, str], after: Mapping[str, str]) -> Dict[str, List[str]]:
    before_paths = set(before)
    after_paths = set(after)
    return {
        "added": sorted(after_paths - before_paths),
        "removed": sorted(before_paths - after_paths),
        "changed": sorted(path for path in before_paths & after_paths
                          if before[path] != after[path]),
    }


def assert_matching_manifests(left: Mapping[str, str], right: Mapping[str, str], message: str) -> None:
    delta = exact_delta(left, right)
    require(not any(delta.values()), message + ": " + json.dumps(delta, ensure_ascii=False))


def run_check(policy: Mapping[str, Any]) -> Dict[str, Any]:
    project_efi = project_path(str(policy["project_efi"]))
    esp_mount = Path(str(policy["esp_mount"]))
    esp_efi = esp_mount / "EFI"
    esp = live_esp_info(esp_mount, policy)
    project_result = validate_efi(project_efi, policy)
    esp_result = validate_efi(esp_efi, policy)
    project_files = file_manifest(project_efi, policy)
    esp_files = file_manifest(esp_efi, policy)
    assert_matching_manifests(project_files, esp_files,
                              "project EFI and mounted ESP differ")
    return {
        "result": "PASS",
        "verified_at": dt.datetime.now().astimezone().isoformat(),
        "project": project_result,
        "esp": esp_result,
        "esp_identity": esp,
        "copies_identical": True,
    }


def matches_all(actual: Set[str], patterns: Sequence[str]) -> Tuple[Set[str], List[str]]:
    unexpected = {path for path in actual
                  if not any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)}
    unmatched = [pattern for pattern in patterns
                 if not any(fnmatch.fnmatchcase(path, pattern) for path in actual)]
    return unexpected, unmatched


def enforce_delta(delta: Mapping[str, List[str]], allowed: Mapping[str, Sequence[str]]) -> None:
    errors: List[str] = []
    for category in ("added", "removed", "changed"):
        unexpected, unmatched = matches_all(set(delta[category]), allowed.get(category, []))
        if unexpected:
            errors.append("unexpected {}: {}".format(category, ", ".join(sorted(unexpected))))
        if unmatched:
            errors.append("expected {} patterns not observed: {}".format(category, ", ".join(unmatched)))
    require(not errors, "EFI delta rejected:\n" + "\n".join(errors))


def ps_quote(value: str) -> str:
    return value.replace("'", "''")


def windows_recovery_files(package_name: str, partition_uuid: str,
                           file_count: int, config_hash: str) -> Dict[str, bytes]:
    ps1 = r'''param(
    [string]$EspDriveLetter = ""
)
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$PackageRoot = $PSScriptRoot
$DriveLetter = $EspDriveLetter.Trim().TrimEnd(":").ToUpperInvariant()
if ([string]::IsNullOrWhiteSpace($DriveLetter)) {
    $DriveLetter = (Read-Host "Enter the drive letter assigned to ESP (for example E)").Trim().TrimEnd(":").ToUpperInvariant()
}
if ($DriveLetter -notmatch '^[A-Z]$') { throw "Invalid ESP drive letter. No files changed." }
$EspRoot = -join @($DriveLetter, ":\")
$Partition = Get-Partition -DriveLetter $DriveLetter
$ExpectedGuid = '__GUID__'
$ActualGuid = ([string]$Partition.Guid).Trim("{}")
if ($ActualGuid -ine $ExpectedGuid) { throw "Wrong ESP UUID. No files changed." }
$Manifest = Get-Content -LiteralPath (Join-Path $PackageRoot "manifest.json") -Raw | ConvertFrom-Json
$BackupEfi = Join-Path $PackageRoot "Backup\EFI"
if ($Manifest.target_partition_guid -ine $ExpectedGuid) { throw "Manifest ESP UUID mismatch." }
Write-Host "Verifying saved EFI backup..."
$ActualFiles = @(Get-ChildItem -LiteralPath $BackupEfi -File -Recurse -Force)
if ($ActualFiles.Count -ne [int]$Manifest.file_count) { throw "Backup contains an unexpected file set." }
$Verified = 0
foreach ($Property in $Manifest.files.PSObject.Properties) {
    $Relative = $Property.Name.Replace("/", "\")
    $Source = Join-Path $BackupEfi $Relative
    if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { throw "Backup file missing: $Relative" }
    $Hash = (Get-FileHash -LiteralPath $Source -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($Hash -ne ([string]$Property.Value).ToLowerInvariant()) { throw "Backup hash mismatch: $Relative" }
    $Verified++
}
if ($Verified -ne [int]$Manifest.file_count) { throw "Backup file count mismatch." }
$Target = Join-Path $EspRoot "EFI"
$Archive = Join-Path $EspRoot ("EFI-BROKEN-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
$MovedCurrent = $false
$CreatedTarget = $false
try {
    if (Test-Path -LiteralPath $Target) {
        Move-Item -LiteralPath $Target -Destination $Archive
        $MovedCurrent = $true
        Write-Host "Saved current EFI as: $Archive"
    }
    New-Item -ItemType Directory -Path $Target | Out-Null
    $CreatedTarget = $true
    Get-ChildItem -LiteralPath $BackupEfi -Force | Copy-Item -Destination $Target -Recurse -Force
    Write-Host "Verifying restored EFI..."
    foreach ($Property in $Manifest.files.PSObject.Properties) {
        $Relative = $Property.Name.Replace("/", "\")
        $Restored = Join-Path $Target $Relative
        if (-not (Test-Path -LiteralPath $Restored -PathType Leaf)) { throw "Restored file missing: $Relative" }
        $Hash = (Get-FileHash -LiteralPath $Restored -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($Hash -ne ([string]$Property.Value).ToLowerInvariant()) { throw "Restored hash mismatch: $Relative" }
    }
    $RestoredFiles = @(Get-ChildItem -LiteralPath $Target -File -Recurse -Force)
    if ($RestoredFiles.Count -ne [int]$Manifest.file_count) { throw "Restored EFI contains an unexpected file set." }
    Write-Host "RESTORE COMPLETED SUCCESSFULLY." -ForegroundColor Green
    Write-Host "No reboot was performed."
}
catch {
    Write-Host "Restore failed; attempting rollback..." -ForegroundColor Red
    if ($CreatedTarget -and (Test-Path -LiteralPath $Target)) {
        Remove-Item -LiteralPath $Target -Recurse -Force
    }
    if ($MovedCurrent -and (Test-Path -LiteralPath $Archive)) {
        Move-Item -LiteralPath $Archive -Destination $Target
        Write-Host "Original EFI restored after failure."
    }
    throw
}
'''.replace("__GUID__", ps_quote(partition_uuid))
    cmd = r'''@echo off
setlocal
fltmc >nul 2>&1
if errorlevel 1 (
  echo Run this recovery as Administrator.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Restore.ps1"
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
'''
    readme = """GA503QR EFI Windows recovery / Windows EFI 恢复包

Package: {name}
Saved files: {count}
Saved config SHA-256: {config_hash}
Target ESP UUID: {uuid}

Windows:
1. Open Terminal as Administrator and use diskpart to assign this ESP a drive letter.
2. Open this recovery directory (it may be on any accessible disk).
3. Right-click RESTORE.cmd and choose Run as administrator.
4. Enter the ESP drive letter when prompted. The script verifies its partition UUID.

脚本先校验分区 UUID 和全部备份文件，再将当前 EFI 保存为
EFI-BROKEN-时间戳，恢复 Backup\\EFI，并逐文件复核。失败时自动回滚。
脚本不会自动重启。
""".format(name=package_name, count=file_count, config_hash=config_hash,
           uuid=partition_uuid)
    return {
        "Restore.ps1": b"\xef\xbb\xbf" + ps1.replace("\n", "\r\n").encode("utf-8"),
        "RESTORE.cmd": cmd.replace("\n", "\r\n").encode("ascii"),
        "README-WINDOWS.txt": b"\xef\xbb\xbf" + readme.replace("\n", "\r\n").encode("utf-8"),
    }


def create_windows_package(source_efi: Path, package: Path,
                           policy: Mapping[str, Any], created_at: str,
                           validate_config: bool = True) -> Dict[str, Any]:
    require(not package.exists(), "Windows recovery package already exists: " + str(package))
    staging = package.with_name("." + package.name + ".staging")
    require(not staging.exists(), "stale staging directory exists: " + str(staging))
    try:
        copy_payload(source_efi, staging / "Backup" / "EFI", policy)
        files = file_manifest(staging / "Backup" / "EFI", policy)
        config_hash = files["OC/config.plist"]
        manifest = {
            "schema": 1,
            "package": package.name,
            "created_at": created_at,
            "target_partition_guid": str(policy["esp_partition_uuid"]).upper(),
            "opencore_version": str(policy["opencore_version"]),
            "config_sha256": config_hash,
            "file_count": len(files),
            "files": files,
        }
        atomic_write(staging / "manifest.json",
                     (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("ascii"))
        for name, content in windows_recovery_files(
                package.name, manifest["target_partition_guid"], len(files), config_hash).items():
            atomic_write(staging / name, content)
        verify_recovery_package(staging, policy, validate_config=validate_config)
        os.replace(str(staging), str(package))
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(str(staging))


def verify_recovery_package(package: Path, policy: Mapping[str, Any],
                            validate_config: bool = True) -> Dict[str, Any]:
    require(package.is_dir(), "recovery package does not exist: " + str(package))
    manifest_path = package / "manifest.json"
    require(manifest_path.is_file(), "recovery package has no manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="ascii"))
    # Recovery packages created before this policy was formalized had the same
    # file map but no schema field. Keep them verifiable; all new packages use 1.
    require(manifest.get("schema", 1) == 1, "unsupported recovery manifest schema")
    require(str(manifest.get("target_partition_guid", "")).upper() ==
            str(policy["esp_partition_uuid"]).upper(), "recovery package targets another ESP")
    expected = manifest.get("files")
    require(isinstance(expected, dict), "recovery manifest has no file map")
    actual = file_manifest(package / "Backup" / "EFI", policy)
    require(actual == expected, "recovery payload hashes do not match manifest")
    require(len(actual) == int(manifest.get("file_count", -1)), "recovery file count mismatch")
    require(actual.get("OC/config.plist") == manifest.get("config_sha256"),
            "recovery config hash does not match manifest")
    powershell_helpers = list(package.glob("*.ps1"))
    cmd_helpers = list(package.glob("*.cmd"))
    readmes = list(package.glob("README*.txt"))
    require(bool(powershell_helpers), "recovery package has no PowerShell restore helper")
    require(bool(cmd_helpers), "recovery package has no CMD restore entrypoint")
    require(bool(readmes), "recovery package has no Windows README")
    validation = validate_efi(package / "Backup" / "EFI", policy) if validate_config else None
    return {
        "result": "PASS",
        "package": str(package),
        "file_count": len(actual),
        "config_sha256": manifest["config_sha256"],
        "efi_validation": validation,
    }


def verify_local_snapshot(snapshot: Path, policy: Mapping[str, Any]) -> Dict[str, Any]:
    require(snapshot.is_dir(), "local snapshot does not exist: " + str(snapshot))
    manifest_path = snapshot / "manifest.json"
    require(manifest_path.is_file(), "local snapshot has no manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    require(manifest.get("schema") == 1, "unsupported local snapshot manifest schema")
    require(str(manifest.get("esp_partition_uuid", "")).upper() ==
            str(policy["esp_partition_uuid"]).upper(), "snapshot targets another ESP")
    expected = manifest.get("files")
    require(isinstance(expected, dict), "snapshot manifest has no file map")
    results: Dict[str, Any] = {}
    copies: Dict[str, Dict[str, str]] = {}
    for name in ("Project-EFI", "ESP-EFI"):
        root = snapshot / name
        actual = file_manifest(root, policy)
        require(actual == expected, name + " does not match snapshot manifest")
        require(len(actual) == int(manifest.get("file_count", -1)),
                name + " file count does not match snapshot manifest")
        require(actual.get("OC/config.plist") == manifest.get("config_sha256"),
                name + " config hash does not match snapshot manifest")
        copies[name] = actual
        results[name] = validate_efi(root, policy)
    assert_matching_manifests(copies["Project-EFI"], copies["ESP-EFI"],
                              "snapshot EFI copies differ")
    return {
        "result": "PASS",
        "snapshot": str(snapshot),
        "file_count": manifest["file_count"],
        "config_sha256": manifest["config_sha256"],
        "copies_identical": True,
        "efi_validation": results,
    }


def sanitize_label(label: str) -> str:
    value = label.strip()
    require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value)),
            "label must use 1-64 ASCII letters, digits, dot, underscore, or hyphen")
    return value


def create_snapshot(policy: Mapping[str, Any], label: str,
                    recovery_root: Optional[Path] = None) -> Dict[str, Any]:
    check = run_check(policy)
    label = sanitize_label(label)
    now = dt.datetime.now().astimezone()
    timestamp = now.strftime("%Y%m%d-%H%M%S")
    created_at = now.isoformat()
    project_efi = project_path(str(policy["project_efi"]))
    esp_mount = Path(str(policy["esp_mount"]))
    esp_efi = esp_mount / "EFI"
    local_name = "EFI-{}-before-{}".format(timestamp, label)
    local_backup = project_path(str(policy["backup_root"])) / local_name
    windows_name = "{}-{}-before-{}".format(policy["windows_recovery_prefix"], timestamp, label)
    windows_root = esp_mount if recovery_root is None else recovery_root.expanduser().resolve()
    if recovery_root is not None:
        windows_root.mkdir(parents=True, exist_ok=True)
        require(not windows_root.is_symlink(), "recovery root must not be a symlink")
        require(os.access(str(windows_root), os.W_OK), "recovery root is not writable: " + str(windows_root))
        require(windows_root.resolve() != esp_mount.resolve(),
                "use the default location for ESP-resident recovery packages")
    windows_package = windows_root / windows_name
    require(not local_backup.exists(), "local backup already exists: " + str(local_backup))
    require(not windows_package.exists(), "Windows package already exists: " + str(windows_package))

    required = payload_size(esp_efi, policy) + 16 * 1024 * 1024
    free = shutil.disk_usage(str(windows_root)).free
    require(free >= required,
            "recovery location needs at least {} bytes free; only {} available".format(required, free))

    local_staging = local_backup.with_name("." + local_backup.name + ".staging")
    require(not local_staging.exists(), "stale local staging directory exists: " + str(local_staging))
    try:
        copy_payload(project_efi, local_staging / "Project-EFI", policy)
        copy_payload(esp_efi, local_staging / "ESP-EFI", policy)
        project_files = file_manifest(local_staging / "Project-EFI", policy)
        esp_files = file_manifest(local_staging / "ESP-EFI", policy)
        assert_matching_manifests(project_files, esp_files, "saved project and ESP copies differ")
        record = {
            "schema": 1,
            "created_at": created_at,
            "label": label,
            "esp_partition_uuid": str(policy["esp_partition_uuid"]).upper(),
            "opencore_version": str(policy["opencore_version"]),
            "config_sha256": esp_files["OC/config.plist"],
            "file_count": len(esp_files),
            "files": esp_files,
            "preflight": check,
        }
        atomic_write(local_staging / "manifest.json",
                     (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        os.replace(str(local_staging), str(local_backup))
    finally:
        if local_staging.exists():
            shutil.rmtree(str(local_staging))

    windows_manifest = create_windows_package(esp_efi, windows_package, policy, created_at)
    result = {
        "result": "PASS",
        "local_backup": str(local_backup),
        "windows_recovery": str(windows_package),
        "windows_recovery_location": "ESP" if recovery_root is None else "local disk",
        "config_sha256": windows_manifest["config_sha256"],
        "file_count": windows_manifest["file_count"],
        "no_efi_changes_performed": True,
    }
    atomic_write(Path(__file__).with_name("latest-efi-snapshot.json"),
                 (json.dumps(result, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return result


def emit_result(value: Mapping[str, Any], report: Optional[Path] = None) -> None:
    rendered = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if report is not None:
        require(not report.exists(), "report already exists; refusing overwrite: " + str(report))
        atomic_write(report, rendered.encode("utf-8"))
    print(rendered, end="")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    subparsers = parser.add_subparsers(dest="command", required=True)

    check = subparsers.add_parser("check", help="validate project EFI, live ESP, and exact equality")
    check.add_argument("--report", type=Path)

    snapshot = subparsers.add_parser("snapshot", help="create local and Windows-accessible recovery copies")
    snapshot.add_argument("--label", required=True, help="short reason, for example before-foo or rog-bridge-v2")
    snapshot.add_argument("--recovery-root", type=Path,
                          help="use this writable local directory for the Windows package instead of the ESP")

    recovery = subparsers.add_parser("verify-recovery", help="verify a generated Windows recovery package")
    recovery.add_argument("package", type=Path)
    recovery.add_argument("--report", type=Path)

    local_snapshot = subparsers.add_parser("verify-snapshot", help="verify a generated local snapshot")
    local_snapshot.add_argument("snapshot", type=Path)
    local_snapshot.add_argument("--report", type=Path)

    compare = subparsers.add_parser("compare", help="enforce an exact before/after EFI delta")
    compare.add_argument("--before", type=Path, required=True)
    compare.add_argument("--after", type=Path, required=True)
    compare.add_argument("--allow-added", action="append", default=[])
    compare.add_argument("--allow-removed", action="append", default=[])
    compare.add_argument("--allow-changed", action="append", default=[])
    compare.add_argument("--report", type=Path)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        policy = load_policy(args.policy)
        if args.command == "check":
            emit_result(run_check(policy), args.report)
        elif args.command == "snapshot":
            emit_result(create_snapshot(policy, args.label, args.recovery_root))
        elif args.command == "verify-recovery":
            emit_result(verify_recovery_package(args.package, policy), args.report)
        elif args.command == "verify-snapshot":
            emit_result(verify_local_snapshot(args.snapshot, policy), args.report)
        elif args.command == "compare":
            before = file_manifest(args.before, policy)
            after = file_manifest(args.after, policy)
            delta = exact_delta(before, after)
            allowed = {
                "added": args.allow_added,
                "removed": args.allow_removed,
                "changed": args.allow_changed,
            }
            enforce_delta(delta, allowed)
            before_validation = validate_efi(args.before, policy)
            after_validation = validate_efi(args.after, policy)
            live_efi = Path(str(policy["esp_mount"])) / "EFI"
            live_check = run_check(policy) if args.after.resolve() == live_efi.resolve() else None
            emit_result({
                "result": "PASS",
                "verified_at": dt.datetime.now().astimezone().isoformat(),
                "before": str(args.before),
                "after": str(args.after),
                "allowed": allowed,
                "delta": delta,
                "before_validation": before_validation,
                "after_validation": after_validation,
                "live_project_and_esp_check": live_check,
            }, args.report)
        else:
            parser.error("unknown command")
        return 0
    except (GuardError, OSError, ValueError, plistlib.InvalidFileException) as error:
        print("STOP: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
