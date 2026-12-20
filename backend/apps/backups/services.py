"""Encrypted PostgreSQL backups and optional S3-compatible uploads.

The dump is produced by ``pg_dump`` in custom format and encrypted with
AES-256-GCM using ``BACKUP_ENCRYPTION_KEY`` before it touches the disk. Only
the encrypted blob is written and optionally uploaded. Logs and command output
never contain the dump, the password or the encryption key.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

#: Format header and sizes of an encrypted backup file.
MAGIC = b"APEBACKUP1"
NONCE_SIZE = 12
KEY_SIZE = 32
AAD = b"ape-scours:backup:v1"

#: Only files matching this pattern are ever pruned.
BACKUP_NAME_RE = re.compile(r"^ape-backup-\d{8}T\d{6}Z\.dump\.enc$")

#: Safety bounds for the external tools.
DUMP_TIMEOUT = 300
RESTORE_TIMEOUT = 900


class BackupError(Exception):
    """Base class for backup failures; messages stay generic."""


class BackupUnavailable(BackupError):
    """A tool, the database or an offsite store is unavailable."""


class BackupCryptoError(BackupError):
    """The backup key is missing or the ciphertext cannot be authenticated."""


def decode_backup_key(raw: str) -> bytes:
    """Decode and validate the base64-encoded 32-byte backup key."""
    value = (raw or "").strip()
    if not value:
        raise BackupCryptoError("BACKUP_ENCRYPTION_KEY is not configured.")
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BackupCryptoError("BACKUP_ENCRYPTION_KEY is invalid.") from exc
    if len(key) != KEY_SIZE:
        raise BackupCryptoError("BACKUP_ENCRYPTION_KEY is invalid.")
    return key


def encrypt_backup(plaintext: bytes, key: bytes) -> bytes:
    """Encrypt a custom-format dump into the versioned binary envelope."""
    if len(key) != KEY_SIZE:
        raise BackupCryptoError("The backup key must be 32 bytes long.")
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, AAD)
    return MAGIC + nonce + ciphertext


def decrypt_backup(blob: bytes, key: bytes) -> bytes:
    """Authenticate and decrypt a backup produced by ``encrypt_backup``."""
    if len(key) != KEY_SIZE:
        raise BackupCryptoError("The backup key must be 32 bytes long.")
    header_size = len(MAGIC) + NONCE_SIZE
    if len(blob) <= header_size or not blob.startswith(MAGIC):
        raise BackupCryptoError("Unsupported backup format.")
    nonce = blob[len(MAGIC) : header_size]
    ciphertext = blob[header_size:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, AAD)
    except InvalidTag as exc:
        raise BackupCryptoError("Backup cannot be authenticated.") from exc


def _database_environment() -> dict[str, str]:
    """Return the PostgreSQL connection environment for pg_dump/pg_restore."""
    database = settings.DATABASES["default"]
    if database.get("ENGINE") != "django.db.backends.postgresql":
        raise BackupUnavailable("Backups require PostgreSQL.")

    env = os.environ.copy()
    env["PGDATABASE"] = str(database.get("NAME") or "")
    env["PGUSER"] = str(database.get("USER") or "")
    host = str(database.get("HOST") or "")
    port = str(database.get("PORT") or "")
    password = str(database.get("PASSWORD") or "")
    if host:
        env["PGHOST"] = host
    if port:
        env["PGPORT"] = port
    if password:
        env["PGPASSWORD"] = password
    return env


def dump_database() -> bytes:
    """Run pg_dump and return the custom-format dump bytes."""
    env = _database_environment()
    command = [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--no-privileges",
    ]
    try:
        result = subprocess.run(  # noqa: S603 - fixed executable, no user arguments
            command,
            env=env,
            capture_output=True,
            timeout=DUMP_TIMEOUT,
            check=False,
        )
    except FileNotFoundError as exc:
        raise BackupUnavailable("pg_dump is not installed.") from exc
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise BackupUnavailable("Database dump failed.") from exc

    if result.returncode != 0:
        raise BackupUnavailable("Database dump failed.")
    return result.stdout


def _s3_config() -> dict[str, str] | None:
    """Return the S3-compatible configuration, or ``None`` when disabled."""
    bucket = (getattr(settings, "BACKUP_S3_BUCKET", "") or "").strip()
    if not bucket:
        return None
    return {
        "bucket": bucket,
        "endpoint_url": (getattr(settings, "BACKUP_S3_ENDPOINT_URL", "") or "").strip(),
        "prefix": (getattr(settings, "BACKUP_S3_PREFIX", "") or "").strip().strip("/"),
        "region": (getattr(settings, "BACKUP_S3_REGION", "") or "us-east-1").strip(),
        "access_key": (getattr(settings, "BACKUP_S3_ACCESS_KEY", "") or "").strip(),
        "secret_key": (getattr(settings, "BACKUP_S3_SECRET_KEY", "") or "").strip(),
    }


def upload_to_s3(name: str, blob: bytes) -> bool:
    """Upload the encrypted backup to the configured S3-compatible bucket.

    Returns ``False`` when no bucket is configured. Raises ``BackupUnavailable``
    on any provider failure; the local encrypted backup is kept either way.
    """
    config = _s3_config()
    if config is None:
        return False

    try:
        import boto3
    except ImportError as exc:  # pragma: no cover - dependency is in requirements
        raise BackupUnavailable("Offsite backup upload is unavailable.") from exc

    kwargs: dict[str, Any] = {"region_name": config["region"]}
    if config["endpoint_url"]:
        kwargs["endpoint_url"] = config["endpoint_url"]
    if config["access_key"] and config["secret_key"]:
        kwargs["aws_access_key_id"] = config["access_key"]
        kwargs["aws_secret_access_key"] = config["secret_key"]

    key_name = f"{config['prefix']}/{name}" if config["prefix"] else name
    try:
        client = boto3.client("s3", **kwargs)
        client.put_object(
            Bucket=config["bucket"],
            Key=key_name,
            Body=blob,
            ContentType="application/octet-stream",
        )
    except Exception as exc:
        raise BackupUnavailable("Offsite backup upload failed.") from exc
    return True


def prune_local(directory: Path, keep_days: int, *, now: datetime | None = None) -> int:
    """Delete local encrypted backups older than ``keep_days``."""
    if keep_days <= 0:
        return 0
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    cutoff = (reference - timedelta(days=keep_days)).timestamp()
    pruned = 0
    if not directory.is_dir():
        return 0
    for path in directory.iterdir():
        if not path.is_file() or not BACKUP_NAME_RE.fullmatch(path.name):
            continue
        if path.stat().st_mtime < cutoff:
            path.unlink()
            pruned += 1
    return pruned


def create_backup(*, now: datetime | None = None) -> dict[str, Any]:
    """Dump, encrypt, store locally, optionally upload and prune old files."""
    key = decode_backup_key(getattr(settings, "BACKUP_ENCRYPTION_KEY", ""))
    directory = Path(settings.BACKUP_DIR)
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise BackupUnavailable("Backup storage is not writable.") from exc

    plaintext = dump_database()
    blob = encrypt_backup(plaintext, key)

    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    name = f"ape-backup-{reference.astimezone(UTC):%Y%m%dT%H%M%SZ}.dump.enc"
    target = directory / name
    temporary = directory / f".{name}.tmp"

    try:
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
            0o600,
        )
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(blob)
        os.replace(temporary, target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise BackupUnavailable("Unable to write the backup.") from exc
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    uploaded = upload_to_s3(name, blob)
    keep_days = int(getattr(settings, "BACKUP_RETENTION_DAYS", 7))
    pruned = prune_local(directory, keep_days, now=reference)
    return {
        "name": name,
        "path": str(target),
        "size": len(blob),
        "uploaded": uploaded,
        "pruned": pruned,
    }


def restore_database(backup_path: str | Path) -> None:
    """Decrypt one backup and pipe it to pg_restore on the configured database."""
    key = decode_backup_key(getattr(settings, "BACKUP_ENCRYPTION_KEY", ""))
    try:
        blob = Path(backup_path).read_bytes()
    except OSError as exc:
        raise BackupUnavailable("Backup file cannot be read.") from exc
    plaintext = decrypt_backup(blob, key)
    env = _database_environment()
    command = [
        "pg_restore",
        "--clean",
        "--if-exists",
        "--no-owner",
        "--no-privileges",
        # The dump is read from stdin, so pg_restore requires an explicit target.
        "--dbname",
        env["PGDATABASE"],
    ]
    try:
        result = subprocess.run(  # noqa: S603 - fixed executable, no user arguments
            command,
            input=plaintext,
            env=env,
            capture_output=True,
            timeout=RESTORE_TIMEOUT,
            check=False,
        )
    except FileNotFoundError as exc:
        raise BackupUnavailable("pg_restore is not installed.") from exc
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise BackupUnavailable("Database restore failed.") from exc

    if result.returncode != 0:
        raise BackupUnavailable("Database restore failed.")
