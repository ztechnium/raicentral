"""RAI-WP05: tested backup/restore of DB, evidence, and keys; RPO/RTO docs.

Covers happy-path logical dump→restore and negative paths (wrong encryption key,
incomplete secrets inventory).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import uuid
from pathlib import Path

import pytest
from cryptography.fernet import InvalidToken
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from rai_gateway.core.config import settings
from rai_gateway.identity.service import CredentialService, RuntimeIdentityService
from rai_gateway.models.evidence import RuntimeTrajectory
from rai_gateway.models.productization import WebhookEndpoint
from rai_gateway.operations.disaster_recovery import check_secrets_inventory
from rai_gateway.registry.domain import AgentStatus, AgentVersionStatus, AISystemStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.sdk.auth import hash_webhook_secret
from rai_gateway.sdk.webhooks import decrypt_webhook_secret, encrypt_webhook_secret

ROOT = Path(__file__).resolve().parents[2]
DR_DOC = ROOT / "docs" / "operations" / "BACKUP_RESTORE_DR.md"
VERIFY_SCRIPT = ROOT / "scripts" / "disaster_recovery" / "verify_restore.py"
BACKUP_SCRIPT = ROOT / "scripts" / "disaster_recovery" / "backup.sh"
RESTORE_SCRIPT = ROOT / "scripts" / "disaster_recovery" / "restore.sh"

POSTGRES_CONTAINER = os.environ.get("RAI_POSTGRES_CONTAINER", "raicentral-postgres-1")
PGUSER = os.environ.get("POSTGRES_USER", "rai_user")
HOST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL",
    os.environ.get(
        "DATABASE_URL",
        "postgresql://rai_user:rai_password@127.0.0.1:5434/rai_gateway",
    ),
)


def _base_url_without_db(url: str) -> str:
    if "?" in url:
        url = url.split("?", 1)[0]
    head, _, _name = url.rpartition("/")
    return head


def _docker_available() -> bool:
    try:
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", POSTGRES_CONTAINER],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


def _pg_exec(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "exec", "-i", POSTGRES_CONTAINER, *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _run_alembic(database_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    alembic_cfg = Config(str(ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    previous = os.environ.get("TEST_DATABASE_URL")
    os.environ["TEST_DATABASE_URL"] = database_url
    try:
        command.upgrade(alembic_cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("TEST_DATABASE_URL", None)
        else:
            os.environ["TEST_DATABASE_URL"] = previous


def _seed_dr_probe(
    db, *, suffix: str, webhook_secret: str, credential_hash: str, evidence_marker: str
):
    registry = RegistryService(db)
    system = registry.create_ai_system(
        system_key=f"dr-sys-{suffix}",
        name="DR Probe System",
        created_by="wp05",
    )
    for status in (AISystemStatus.UNDER_REVIEW, AISystemStatus.APPROVED):
        registry.transition_ai_system(system.id, status.value, updated_by="wp05")

    agent = registry.create_agent(
        system.id,
        agent_key=f"dr-agent-{suffix}",
        name="DR Probe Agent",
        created_by="wp05",
    )
    for status in (AgentStatus.UNDER_REVIEW, AgentStatus.APPROVED):
        registry.transition_agent(agent.id, status.value, updated_by="wp05")

    version = registry.create_agent_version(agent.id, created_by="wp05")
    for status in (AgentVersionStatus.UNDER_REVIEW, AgentVersionStatus.APPROVED):
        registry.transition_agent_version(version.id, status.value, updated_by="wp05")

    identity = RuntimeIdentityService(db).create_runtime_identity(
        agent_id=agent.id,
        agent_version_id=version.id,
        name="DR Probe Identity",
        created_by="wp05",
    )
    issued = CredentialService(db).issue_credential(identity.id, created_by="wp05")
    issued.credential.key_hash = credential_hash
    db.commit()

    traj = RuntimeTrajectory(
        ai_system_id=system.id,
        agent_id=agent.id,
        agent_version_id=version.id,
        runtime_identity_id=identity.id,
        session_key=evidence_marker,
        status="ACTIVE",
        event_count=1,
        finding_count=0,
    )
    db.add(traj)

    endpoint = WebhookEndpoint(
        name=f"dr-hook-{suffix}",
        url="https://example.com/hooks/dr",
        secret_hash=hash_webhook_secret(webhook_secret),
        secret_prefix=webhook_secret[:8],
        secret_ciphertext=encrypt_webhook_secret(webhook_secret),
        event_types=["governance.decision"],
        enabled=True,
        status="ACTIVE",
        created_by="wp05",
    )
    db.add(endpoint)
    db.commit()
    return {
        "endpoint_id": str(endpoint.id),
        "traj_id": str(traj.id),
        "cred_id": str(issued.credential.id),
    }


# ---------------------------------------------------------------------------
# Documentation / packaging
# ---------------------------------------------------------------------------


def test_rpo_rto_documented_in_dr_runbook():
    text_doc = DR_DOC.read_text(encoding="utf-8")
    assert "RPO" in text_doc and "RTO" in text_doc
    for needle in ("Pilot", "Production", "Regulated", "≤ 24h", "≤ 1h", "≤ 15m"):
        assert needle in text_doc
    assert "EVIDENCE_ENCRYPTION_KEY" in text_doc
    assert "runtime_credentials" in text_doc or "credential" in text_doc.lower()
    assert "evidence" in text_doc.lower()
    assert "scripts/disaster_recovery" in text_doc


def test_backup_restore_scripts_exist_and_are_executable():
    assert BACKUP_SCRIPT.is_file()
    assert RESTORE_SCRIPT.is_file()
    assert VERIFY_SCRIPT.is_file()
    assert os.access(BACKUP_SCRIPT, os.X_OK)
    assert os.access(RESTORE_SCRIPT, os.X_OK)


# ---------------------------------------------------------------------------
# Secrets inventory (negative paths)
# ---------------------------------------------------------------------------


def test_secrets_inventory_rejects_missing_required_keys():
    inventory = {
        "required": {
            "EVIDENCE_ENCRYPTION_KEY": False,
            "JWT_SECRET_KEY": True,
            "DATABASE_URL": True,
        }
    }
    errors = check_secrets_inventory(inventory, require_env=False)
    assert any("EVIDENCE_ENCRYPTION_KEY" in e for e in errors)


def test_secrets_inventory_passes_when_complete():
    inventory = {
        "required": {
            k: True
            for k in ("EVIDENCE_ENCRYPTION_KEY", "JWT_SECRET_KEY", "DATABASE_URL")
        }
    }
    assert check_secrets_inventory(inventory, require_env=False) == []


def test_verify_restore_cli_fails_on_incomplete_inventory(tmp_path: Path):
    inv = tmp_path / "secrets-inventory.json"
    inv.write_text(
        json.dumps(
            {
                "required": {
                    "EVIDENCE_ENCRYPTION_KEY": True,
                    "JWT_SECRET_KEY": False,
                    "DATABASE_URL": True,
                }
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        ["python3", str(VERIFY_SCRIPT), "--inventory", str(inv)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "JWT_SECRET_KEY" in result.stderr


# ---------------------------------------------------------------------------
# Encryption keys (negative path)
# ---------------------------------------------------------------------------


def test_wrong_encryption_key_cannot_decrypt_restored_secret(monkeypatch):
    good = "g" * 48
    bad = "b" * 48
    monkeypatch.setattr(settings, "evidence_encryption_key", good)
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", None)
    ciphertext = encrypt_webhook_secret("whsec_dr_probe")

    monkeypatch.setattr(settings, "evidence_encryption_key", bad)
    with pytest.raises(InvalidToken):
        decrypt_webhook_secret(ciphertext)


def test_correct_encryption_key_decrypts_after_simulated_restore(monkeypatch):
    key = "k" * 48
    monkeypatch.setattr(settings, "evidence_encryption_key", key)
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", None)
    plaintext = "whsec_after_restore"
    ciphertext = encrypt_webhook_secret(plaintext)
    assert decrypt_webhook_secret(ciphertext) == plaintext


# ---------------------------------------------------------------------------
# Logical dump → restore (DB + evidence markers + key material)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _docker_available(), reason="Postgres container not running")
def test_pg_dump_restore_preserves_evidence_and_keys(monkeypatch, tmp_path: Path):
    """Create DB → seed evidence + encrypted keys → dump → restore → verify."""
    suffix = uuid.uuid4().hex[:8]
    src_db = f"rai_wp05_src_{suffix}"
    dst_db = f"rai_wp05_dst_{suffix}"
    dump_path = tmp_path / "rai-db.dump"
    container_dump = f"/tmp/rai_wp05_{suffix}.dump"

    head = _base_url_without_db(HOST_DB_URL)
    src_url = f"{head}/{src_db}"
    dst_url = f"{head}/{dst_db}"

    enc_key = "e" * 48
    monkeypatch.setattr(settings, "evidence_encryption_key", enc_key)
    monkeypatch.setattr(settings, "evidence_encryption_key_previous", None)
    webhook_secret = f"whsec_{suffix}"
    credential_plaintext = f"rai_rt_probe.{suffix}"
    credential_hash = hashlib.sha256(credential_plaintext.encode("utf-8")).hexdigest()
    evidence_marker = f"dr-evidence-{suffix}"

    try:
        _pg_exec(
            "psql", "-U", PGUSER, "-d", "postgres", "-c", f'CREATE DATABASE "{src_db}"'
        )
        _run_alembic(src_url)

        engine = create_engine(src_url)
        Session = sessionmaker(bind=engine)
        db = Session()
        try:
            ids = _seed_dr_probe(
                db,
                suffix=suffix,
                webhook_secret=webhook_secret,
                credential_hash=credential_hash,
                evidence_marker=evidence_marker,
            )
        finally:
            db.close()
            engine.dispose()

        _pg_exec(
            "pg_dump",
            "-U",
            PGUSER,
            "-d",
            src_db,
            "--format=custom",
            "-f",
            container_dump,
        )
        subprocess.run(
            ["docker", "cp", f"{POSTGRES_CONTAINER}:{container_dump}", str(dump_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        assert dump_path.is_file() and dump_path.stat().st_size > 0

        _pg_exec(
            "psql", "-U", PGUSER, "-d", "postgres", "-c", f'CREATE DATABASE "{dst_db}"'
        )
        subprocess.run(
            ["docker", "cp", str(dump_path), f"{POSTGRES_CONTAINER}:{container_dump}"],
            check=True,
            capture_output=True,
            text=True,
        )
        restore = _pg_exec(
            "pg_restore",
            "-U",
            PGUSER,
            "-d",
            dst_db,
            "--no-owner",
            "--role",
            PGUSER,
            container_dump,
            check=False,
        )
        if restore.returncode not in (0, 1):
            pytest.fail(f"pg_restore failed: {restore.stderr}")

        dest_engine = create_engine(dst_url)
        with dest_engine.connect() as conn:
            hook = (
                conn.execute(
                    text(
                        "SELECT secret_ciphertext, secret_hash "
                        "FROM webhook_endpoints WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": ids["endpoint_id"]},
                )
                .mappings()
                .one()
            )
            traj_row = (
                conn.execute(
                    text(
                        "SELECT session_key FROM runtime_trajectories "
                        "WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": ids["traj_id"]},
                )
                .mappings()
                .one()
            )
            cred_row = (
                conn.execute(
                    text(
                        "SELECT key_hash FROM runtime_credentials "
                        "WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": ids["cred_id"]},
                )
                .mappings()
                .one()
            )

        assert traj_row["session_key"] == evidence_marker
        assert cred_row["key_hash"] == credential_hash
        assert decrypt_webhook_secret(hook["secret_ciphertext"]) == webhook_secret
        assert hook["secret_hash"] == hash_webhook_secret(webhook_secret)

        monkeypatch.setattr(settings, "evidence_encryption_key", "x" * 48)
        with pytest.raises(InvalidToken):
            decrypt_webhook_secret(hook["secret_ciphertext"])

        dest_engine.dispose()
    finally:
        _pg_exec(
            "psql",
            "-U",
            PGUSER,
            "-d",
            "postgres",
            "-c",
            f'DROP DATABASE IF EXISTS "{src_db}"',
            check=False,
        )
        _pg_exec(
            "psql",
            "-U",
            PGUSER,
            "-d",
            "postgres",
            "-c",
            f'DROP DATABASE IF EXISTS "{dst_db}"',
            check=False,
        )
        _pg_exec("rm", "-f", container_dump, check=False)
