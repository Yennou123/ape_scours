"""Tests for encrypted PostgreSQL backups and restores."""

from __future__ import annotations

import base64
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from apps.backups import services
from django.core.management import call_command
from django.core.management.base import CommandError

KEY = base64.b64encode(b"k" * services.KEY_SIZE).decode("ascii")
PLAINTEXT = b"PGDMP fictitious custom dump content"


@pytest.fixture(autouse=True)
def backup_settings(settings, tmp_path) -> None:
    """Isolate each test with a key, a temp directory and no S3."""
    settings.BACKUP_ENCRYPTION_KEY = KEY
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.BACKUP_RETENTION_DAYS = 7
    settings.BACKUP_S3_ENDPOINT_URL = ""
    settings.BACKUP_S3_BUCKET = ""
    settings.BACKUP_S3_PREFIX = "ape-scours/backups"
    settings.BACKUP_S3_REGION = "us-east-1"
    settings.BACKUP_S3_ACCESS_KEY = ""
    settings.BACKUP_S3_SECRET_KEY = ""


@pytest.fixture
def postgres_databases(settings, monkeypatch) -> dict:
    """Expose a fictitious PostgreSQL connection for pg_dump/pg_restore."""
    database = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "ape_scours",
        "USER": "ape_scours",
        "PASSWORD": "fictitious-db-password",
        "HOST": "db",
        "PORT": "5432",
    }
    monkeypatch.setitem(settings.DATABASES, "default", database)
    return database


def encrypted_file(directory: Path, dump: bytes = PLAINTEXT) -> Path:
    """Write one valid encrypted backup file."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "ape-backup-20261220T120000Z.dump.enc"
    key = services.decode_backup_key(KEY)
    path.write_bytes(services.encrypt_backup(dump, key))
    return path


def test_encrypt_decrypt_roundtrip_hides_the_dump() -> None:
    """The stored blob is authenticated, opaque and decryptable with the key."""
    key = services.decode_backup_key(KEY)

    blob = services.encrypt_backup(PLAINTEXT, key)

    assert blob.startswith(services.MAGIC)
    assert PLAINTEXT not in blob
    assert services.decrypt_backup(blob, key) == PLAINTEXT


def test_decrypt_rejects_tampered_or_truncated_blobs() -> None:
    """Tampering, truncation and a wrong key all fail authentication."""
    key = services.decode_backup_key(KEY)
    blob = services.encrypt_backup(PLAINTEXT, key)

    tampered = blob[:-1] + bytes([blob[-1] ^ 1])
    with pytest.raises(services.BackupCryptoError):
        services.decrypt_backup(tampered, key)
    with pytest.raises(services.BackupCryptoError):
        services.decrypt_backup(blob[:-5], key)
    with pytest.raises(services.BackupCryptoError):
        services.decrypt_backup(b"not-a-backup", key)
    with pytest.raises(services.BackupCryptoError):
        services.decrypt_backup(blob, b"x" * services.KEY_SIZE)


def test_decode_backup_key_rejects_missing_or_malformed_values() -> None:
    """A missing, non-base64 or wrong-length key is refused."""
    for raw in ["", "not-base64!", base64.b64encode(b"short").decode("ascii")]:
        with pytest.raises(services.BackupCryptoError):
            services.decode_backup_key(raw)


def test_dump_database_uses_password_env_not_argv(postgres_databases, monkeypatch) -> None:
    """pg_dump receives the password through the environment only."""
    calls: list[tuple] = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=PLAINTEXT, stderr=b"")

    monkeypatch.setattr(services.subprocess, "run", fake_run)

    assert services.dump_database() == PLAINTEXT

    command, kwargs = calls[0]
    assert command == ["pg_dump", "--format=custom", "--no-owner", "--no-privileges"]
    assert "fictitious-db-password" not in command
    assert kwargs["env"]["PGPASSWORD"] == "fictitious-db-password"
    assert kwargs["env"]["PGDATABASE"] == "ape_scours"
    assert kwargs["env"]["PGHOST"] == "db"
    assert kwargs["env"]["PGPORT"] == "5432"
    assert kwargs["timeout"] == services.DUMP_TIMEOUT
    assert kwargs["capture_output"] is True


def test_dump_database_failures_are_generic(postgres_databases, monkeypatch) -> None:
    """Missing tool, timeout and non-zero exit all raise generic errors."""
    monkeypatch.setattr(
        services.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError()),
    )
    with pytest.raises(services.BackupUnavailable):
        services.dump_database()

    monkeypatch.setattr(
        services.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=b"", stderr=b"x"),
    )
    with pytest.raises(services.BackupUnavailable):
        services.dump_database()


def test_dump_database_requires_postgresql(settings, monkeypatch) -> None:
    """SQLite development databases cannot be backed up with pg_dump."""
    monkeypatch.setitem(
        settings.DATABASES,
        "default",
        {"ENGINE": "django.db.backends.sqlite3", "NAME": "dev.sqlite3"},
    )

    with pytest.raises(services.BackupUnavailable):
        services.dump_database()


def test_create_backup_writes_only_ciphertext_and_prunes_old_files(tmp_path, monkeypatch) -> None:
    """A backup is opaque on disk, keeps recent files and removes expired ones."""
    monkeypatch.setattr(services, "dump_database", lambda: PLAINTEXT)
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

    old = backup_dir / "ape-backup-20261201T120000Z.dump.enc"
    old.write_bytes(b"old encrypted backup")
    old_ts = (now - timedelta(days=10)).timestamp()
    os.utime(old, (old_ts, old_ts))
    recent = backup_dir / "ape-backup-20261219T120000Z.dump.enc"
    recent.write_bytes(b"recent encrypted backup")
    recent_ts = (now - timedelta(days=1)).timestamp()
    os.utime(recent, (recent_ts, recent_ts))
    unrelated = backup_dir / "notes.txt"
    unrelated.write_text("fictitious note", encoding="utf-8")
    os.utime(unrelated, (old_ts, old_ts))

    info = services.create_backup(now=now)

    assert info["name"] == "ape-backup-20261220T120000Z.dump.enc"
    assert info["uploaded"] is False
    assert info["pruned"] == 1
    target = backup_dir / info["name"]
    assert target.exists()
    blob = target.read_bytes()
    assert PLAINTEXT not in blob
    key = services.decode_backup_key(KEY)
    assert services.decrypt_backup(blob, key) == PLAINTEXT
    assert not old.exists()
    assert recent.exists()
    assert unrelated.exists()
    leftovers = list(backup_dir.glob("*.tmp"))
    assert leftovers == []


def test_create_backup_reports_unwritable_storage_without_traceback(
    monkeypatch,
) -> None:
    """A storage permission error becomes a generic BackupUnavailable."""
    monkeypatch.setattr(services, "dump_database", lambda: PLAINTEXT)

    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(services.os, "open", denied)

    with pytest.raises(services.BackupUnavailable, match="Unable to write"):
        services.create_backup()


def test_create_backup_uploads_to_s3_compatible_store(settings, monkeypatch) -> None:
    """A configured bucket receives the encrypted blob with the expected key."""
    settings.BACKUP_S3_ENDPOINT_URL = "https://s3.example.test"
    settings.BACKUP_S3_BUCKET = "ape-scours-backups"
    settings.BACKUP_S3_ACCESS_KEY = "fictitious-access"
    settings.BACKUP_S3_SECRET_KEY = "fictitious-secret"
    settings.BACKUP_S3_REGION = "eu-west-1"
    monkeypatch.setattr(services, "dump_database", lambda: PLAINTEXT)
    recorded: dict = {}

    def fake_client(service, **kwargs):
        recorded["service"] = service
        recorded["client_kwargs"] = kwargs

        def put_object(**payload):
            recorded["payload"] = payload

        return SimpleNamespace(put_object=put_object)

    fake_boto3 = SimpleNamespace(client=fake_client)
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

    info = services.create_backup(now=now)

    assert info["uploaded"] is True
    assert recorded["service"] == "s3"
    assert recorded["client_kwargs"] == {
        "region_name": "eu-west-1",
        "endpoint_url": "https://s3.example.test",
        "aws_access_key_id": "fictitious-access",
        "aws_secret_access_key": "fictitious-secret",
    }
    payload = recorded["payload"]
    assert payload["Bucket"] == "ape-scours-backups"
    assert payload["Key"] == ("ape-scours/backups/ape-backup-20261220T120000Z.dump.enc")
    key = services.decode_backup_key(KEY)
    assert services.decrypt_backup(payload["Body"], key) == PLAINTEXT


def test_upload_failure_keeps_the_local_backup(settings, monkeypatch) -> None:
    """A failed offsite upload raises but leaves the local encrypted file."""
    settings.BACKUP_S3_BUCKET = "ape-scours-backups"
    monkeypatch.setattr(services, "dump_database", lambda: PLAINTEXT)

    def failing_client(service, **kwargs):
        def put_object(**payload):
            raise RuntimeError("fictitious outage")

        return SimpleNamespace(put_object=put_object)

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=failing_client))
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

    with pytest.raises(services.BackupUnavailable):
        services.create_backup(now=now)

    target = Path(settings.BACKUP_DIR) / "ape-backup-20261220T120000Z.dump.enc"
    assert target.exists()


def test_upload_disabled_returns_false() -> None:
    """Without a bucket, no S3 client is created and False is returned."""
    assert services.upload_to_s3("backup.dump.enc", b"blob") is False


def test_restore_database_pipes_plaintext_to_pg_restore(
    tmp_path, postgres_databases, monkeypatch
) -> None:
    """Restore decrypts in memory and feeds pg_restore without touching disk."""
    path = encrypted_file(tmp_path / "backups")
    calls: list[tuple] = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(services.subprocess, "run", fake_run)

    services.restore_database(path)

    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command == [
        "pg_restore",
        "--clean",
        "--if-exists",
        "--no-owner",
        "--no-privileges",
        "--dbname",
        "ape_scours",
    ]
    assert kwargs["input"] == PLAINTEXT
    assert "fictitious-db-password" not in command
    assert kwargs["env"]["PGPASSWORD"] == "fictitious-db-password"
    assert path.exists()


def test_restore_database_rejects_wrong_key_and_missing_file(
    tmp_path, settings, postgres_databases, monkeypatch
) -> None:
    """A wrong key or absent file fails before any restore is attempted."""
    path = encrypted_file(tmp_path / "backups")
    monkeypatch.setattr(
        services.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("pg_restore must not be called."),
    )

    with pytest.raises(services.BackupUnavailable):
        services.restore_database(tmp_path / "missing.dump.enc")

    settings.BACKUP_ENCRYPTION_KEY = base64.b64encode(b"z" * services.KEY_SIZE).decode()
    with pytest.raises(services.BackupCryptoError):
        services.restore_database(path)


def test_restore_database_reports_pg_restore_failure_generically(
    tmp_path, postgres_databases, monkeypatch
) -> None:
    """A non-zero pg_restore exit raises a generic BackupUnavailable."""
    path = encrypted_file(tmp_path / "backups")
    monkeypatch.setattr(
        services.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=b"", stderr=b"x"),
    )

    with pytest.raises(services.BackupUnavailable, match="restore failed"):
        services.restore_database(path)


def test_backup_command_reports_counters_and_missing_key(settings, monkeypatch, capsys) -> None:
    """The command prints neutral counters and fails clearly without a key."""
    monkeypatch.setattr(services, "dump_database", lambda: PLAINTEXT)

    call_command("backup_database")
    output = capsys.readouterr().out
    assert "uploaded=false" in output
    assert "pruned=" in output

    settings.BACKUP_ENCRYPTION_KEY = ""
    with pytest.raises(CommandError):
        call_command("backup_database")


def test_restore_command_requires_explicit_confirmation(monkeypatch, capsys) -> None:
    """A restore without --confirm is refused before any work."""
    monkeypatch.setattr(
        "apps.backups.management.commands.restore_database.restore_database",
        lambda path: pytest.fail("Restore must not start without --confirm."),
    )

    with pytest.raises(CommandError):
        call_command("restore_database", "some-backup.dump.enc")

    monkeypatch.setattr(
        "apps.backups.management.commands.restore_database.restore_database",
        lambda path: None,
    )
    call_command("restore_database", "some-backup.dump.enc", "--confirm")
    assert "restore completed" in capsys.readouterr().out
