"""Read-only, bounded MEGA archive audit for the Render service.

The command downloads a pinned rclone release to a temporary directory, verifies
its published SHA-256, then uses the existing RCLONE_CONFIG path. It only lists
remote objects and streams bytes for SHA-256 calculation; it never uploads,
moves, deletes, syncs, or rewrites remote data.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import selectors
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

import requests

RCLONE_VERSION = "1.76.0"
RCLONE_URL = (
    "https://github.com/rclone/rclone/releases/download/v1.76.0/"
    "rclone-v1.76.0-linux-amd64.zip"
)
RCLONE_ZIP_SHA256 = "b00f00b3266c3764413afe599d3ec316f6f43b3e0ea8a0bc1d186d2133e46df7"
MAX_LISTING_BYTES = 8 * 1024 * 1024
MAX_FILES_TO_HASH = 100
MAX_TOTAL_HASH_BYTES = 1024 * 1024 * 1024
MAX_SINGLE_FILE_BYTES = 512 * 1024 * 1024
HASH_TIMEOUT_SECONDS = 180
# Current MSCYF canonical stores only. Legacy scanner archives are intentionally
# excluded: DEF1d supplies Daily/1H history; M1WEEK supplies canonical M1
# plus its manifest. This audit remains read-only.
CANDIDATE_PATHS = (
    "MSC/MSCYF/RELEASES/DEF1d",
    "MSC/MSCYF/INTRADAY/M1WEEK",
)
_SHA_LINE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+[* ]?(.+?)\s*$")


def _parse_sha_manifest(raw: bytes) -> dict[str, str]:
    """Parse common text/JSON manifests; return path -> lowercase digest."""
    result: dict[str, str] = {}
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None

    def walk(value):
        if isinstance(value, dict):
            digest = value.get("sha256") or value.get("SHA256") or value.get("sha_256")
            name = value.get("path") or value.get("file") or value.get("filename") or value.get("name")
            if isinstance(digest, str) and re.fullmatch(r"[0-9a-fA-F]{64}", digest) and isinstance(name, str):
                result[PurePosixPath(name.strip()).as_posix()] = digest.lower()
            for key, child in value.items():
                if isinstance(key, str) and re.fullmatch(r"[0-9a-fA-F]{64}", str(child or "")):
                    result[PurePosixPath(key.strip()).as_posix()] = str(child).lower()
                if isinstance(child, (dict, list)):
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    if payload is not None:
        walk(payload)
        if result:
            return result

    text = raw.decode("utf-8-sig", errors="replace")
    for line in text.splitlines():
        match = _SHA_LINE.match(line)
        if match:
            digest, name = match.groups()
            result[PurePosixPath(name.strip()).as_posix()] = digest.lower()
    return result


def _is_manifest_name(name: str) -> bool:
    lowered = name.lower()
    return any(token in lowered for token in ("manifest", "sha256", "checksum", "hash"))


def _download_rclone(target_dir: Path) -> Path:
    archive = target_dir / "rclone.zip"
    digest = hashlib.sha256()
    with requests.get(RCLONE_URL, stream=True, timeout=(15, 90)) as response:
        response.raise_for_status()
        with archive.open("wb") as output:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    digest.update(chunk)
                    output.write(chunk)
    if digest.hexdigest() != RCLONE_ZIP_SHA256:
        raise RuntimeError("Rclone archive SHA-256 mismatch")
    expected_member = f"rclone-v{RCLONE_VERSION}-linux-amd64/rclone"
    executable = target_dir / "rclone"
    with zipfile.ZipFile(archive) as zipped:
        try:
            info = zipped.getinfo(expected_member)
        except KeyError as exc:
            raise RuntimeError("Pinned rclone executable missing from release archive") from exc
        with zipped.open(info) as source, executable.open("wb") as output:
            shutil.copyfileobj(source, output, length=1024 * 1024)
    executable.chmod(0o700)
    archive.unlink()
    return executable


def _run_json(executable: Path, config_path: str, remote_path: str) -> list[dict]:
    command = [
        str(executable), "--config", config_path, "--log-level", "ERROR",
        "lsjson", "--recursive", "--files-only", "--max-depth", "4",
        remote_path,
    ]
    completed = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=90, check=False,
    )
    if completed.returncode:
        # Never relay stderr: backend errors can contain private endpoint details.
        raise RuntimeError(f"remote listing failed (rclone exit {completed.returncode})")
    if len(completed.stdout) > MAX_LISTING_BYTES:
        raise RuntimeError("remote listing exceeded the bounded 8 MiB limit")
    payload = json.loads(completed.stdout.decode("utf-8"))
    if not isinstance(payload, list):
        raise RuntimeError("unexpected remote listing format")
    return payload


def _stream_sha256(executable: Path, config_path: str, remote_file: str) -> tuple[str, int]:
    command = [
        str(executable), "--config", config_path, "--log-level", "ERROR",
        "cat", remote_file,
    ]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert process.stdout is not None
    digest = hashlib.sha256()
    total = 0
    started = time.monotonic()
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    try:
        while True:
            if time.monotonic() - started > HASH_TIMEOUT_SECONDS:
                process.kill()
                raise TimeoutError("remote file read timed out")
            events = selector.select(timeout=1)
            if not events:
                if process.poll() is not None:
                    break
                continue
            chunk = os.read(process.stdout.fileno(), 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SINGLE_FILE_BYTES:
                process.kill()
                raise ValueError("remote file exceeded the 512 MiB per-file limit")
            digest.update(chunk)
        return_code = process.wait(timeout=5)
        if return_code:
            raise RuntimeError(f"remote file read failed (rclone exit {return_code})")
        return digest.hexdigest(), total
    finally:
        selector.close()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()


def audit_mega_readonly() -> dict:
    """Audit known MEGA paths without mutating any remote object."""
    config_value = os.getenv("RCLONE_CONFIG", "").strip()
    if not config_value:
        return {"status": "BLOCKED", "reason": "RCLONE_CONFIG non configurata"}
    config_path = Path(config_value).expanduser()
    if not config_path.is_file():
        return {
            "status": "BLOCKED",
            "reason": "RCLONE_CONFIG presente ma non punta a un file leggibile",
        }

    report: dict = {
        "status": "PARTIAL",
        "rclone_version": RCLONE_VERSION,
        "config": "presente (valore non esposto)",
        "paths": [],
        "hashes": [],
        "limits": {
            "max_files": MAX_FILES_TO_HASH,
            "max_total_bytes": MAX_TOTAL_HASH_BYTES,
            "max_single_file_bytes": MAX_SINGLE_FILE_BYTES,
        },
    }

    with tempfile.TemporaryDirectory(prefix="mega-readonly-audit-") as temp:
        temp_dir = Path(temp)
        executable = _download_rclone(temp_dir)
        listing = subprocess.run(
            [str(executable), "--config", str(config_path.resolve()), "--log-level", "ERROR", "listremotes"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=False,
        )
        if listing.returncode:
            raise RuntimeError("rclone could not read configured remotes")
        remotes = [
            line.strip().rstrip(":").lower()
            for line in listing.stdout.decode("utf-8", errors="replace").splitlines()
            if line.strip()
        ]
        report["configured_remotes"] = remotes
        if "mega" not in remotes:
            report["status"] = "BLOCKED"
            report["reason"] = "Remote 'mega:' non presente nella configurazione"
            return report

        all_files: dict[str, dict] = {}
        for relative in CANDIDATE_PATHS:
            remote = f"mega:{relative}"
            try:
                entries = _run_json(executable, str(config_path.resolve()), remote)
                files = []
                for item in entries:
                    if item.get("IsDir"):
                        continue
                    name = str(item.get("Path", "")).strip("/")
                    if not name:
                        continue
                    full_path = f"{remote.rstrip('/')}/{name}"
                    entry = {
                        "path": full_path,
                        "size": int(item.get("Size", -1)),
                        "name": PurePosixPath(name).name,
                    }
                    files.append(entry)
                    all_files[full_path] = entry
                report["paths"].append({
                    "path": remote,
                    "readable": True,
                    "files": len(files),
                    "manifest_candidates": [
                        item["name"] for item in files
                        if any(token in item["name"].lower()
                               for token in ("manifest", "sha256", "checksum", "hash"))
                    ],
                })
            except Exception as exc:
                report["paths"].append({
                    "path": remote,
                    "readable": False,
                    "error": type(exc).__name__,
                })

        # Stream remote manifest files first so their expected hashes can be
        # compared with calculated hashes; all other files are hashed afterward.
        files = list(all_files.values())
        files.sort(key=lambda item: (
            0 if any(token in item["name"].lower()
                     for token in ("manifest", "sha256", "checksum", "hash")) else 1,
            item["path"],
        ))
        expected: dict[str, str] = {}
        manifest_errors = []
        for item in files:
            if not _is_manifest_name(item["name"]):
                continue
            try:
                raw = subprocess.run(
                    [str(executable), "--config", str(config_path.resolve()), "--log-level", "ERROR",
                     "cat", item["path"]],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    timeout=HASH_TIMEOUT_SECONDS, check=True,
                ).stdout
                if len(raw) > 5 * 1024 * 1024:
                    raise ValueError("manifest exceeds 5 MiB")
                parsed = _parse_sha_manifest(raw)
                parent = str(PurePosixPath(item["path"]).parent)
                for name, digest in parsed.items():
                    expected[f"{parent}/{name}".replace("//", "/")] = digest
                    expected[name] = digest
            except Exception as exc:
                manifest_errors.append({"file": item["path"], "error": type(exc).__name__})

        total_bytes = 0
        hashed = 0
        matched = 0
        mismatched = 0
        unreferenced = 0
        skipped = 0
        for item in files:
            if hashed >= MAX_FILES_TO_HASH:
                skipped += 1
                continue
            size = item["size"]
            if size < 0 or size > MAX_SINGLE_FILE_BYTES or total_bytes + size > MAX_TOTAL_HASH_BYTES:
                skipped += 1
                continue
            try:
                digest, actual_size = _stream_sha256(executable, str(config_path.resolve()), item["path"])
                if size >= 0 and actual_size != size:
                    mismatched += 1
                    status = "SIZE_MISMATCH"
                else:
                    expected_digest = expected.get(item["path"])
                    if expected_digest is None:
                        expected_digest = expected.get(item["name"])
                    if expected_digest is None:
                        if not _is_manifest_name(item["name"]):
                            unreferenced += 1
                        status = "MANIFEST_SELF_UNREFERENCED" if _is_manifest_name(item["name"]) else "HASH_CALCULATED_NO_REFERENCE"
                    elif digest == expected_digest:
                        matched += 1
                        status = "MATCH"
                    else:
                        mismatched += 1
                        status = "HASH_MISMATCH"
                report["hashes"].append({
                    "path": item["path"],
                    "bytes": actual_size,
                    "sha256": digest,
                    "status": status,
                })
                total_bytes += actual_size
                hashed += 1
            except Exception as exc:
                skipped += 1
                report["hashes"].append({
                    "path": item["path"],
                    "status": "READ_ERROR",
                    "error": type(exc).__name__,
                })

        report["manifest_errors"] = manifest_errors
        report["hash_summary"] = {
            "hashed": hashed,
            "matched_manifest": matched,
            "mismatched": mismatched,
            "no_reference": unreferenced,
            "skipped_or_failed": skipped,
            "bytes_read": total_bytes,
        }
        any_read = any(item["readable"] and item["files"] > 0 for item in report["paths"])
        if mismatched:
            report["status"] = "FAIL"
        elif any_read and skipped == 0 and unreferenced == 0 and manifest_errors == []:
            report["status"] = "PASS"
        elif any_read:
            report["status"] = "PARTIAL"
        else:
            report["status"] = "NO_DATA"
    return report


def format_mega_audit(report: dict) -> str:
    """Compact, secret-safe Telegram summary; never prints config values."""
    lines = [
        f"MEGA audit sola lettura: {report.get('status', 'UNKNOWN')}",
        f"Rclone: {report.get('rclone_version', 'non avviato')}",
        f"Configurazione: {report.get('config', 'non verificata')}",
    ]
    if report.get("reason"):
        lines.append("Motivo: " + str(report["reason"]))
    for item in report.get("paths", []):
        state = "OK" if item.get("readable") else "ERRORE"
        lines.append(f"- {item['path']}: {state}, {item.get('files', 0)} file")
        if item.get("manifest_candidates"):
            lines.append("  Manifest: " + ", ".join(item["manifest_candidates"][:8]))
    summary = report.get("hash_summary")
    if summary:
        lines += [
            "SHA-256:",
            f"- calcolati: {summary['hashed']}",
            f"- corrispondenze manifest: {summary['matched_manifest']}",
            f"- divergenze/dimensioni errate: {summary['mismatched']}",
            f"- senza hash atteso: {summary['no_reference']}",
            f"- saltati/errori: {summary['skipped_or_failed']}",
            f"- byte letti: {summary['bytes_read']}",
        ]
    for item in report.get("hashes", []):
        if item.get("status") in {"HASH_MISMATCH", "SIZE_MISMATCH", "READ_ERROR"}:
            lines.append(f"ANOMALIA {item['status']}: {item['path']}")
    return "\n".join(lines)
