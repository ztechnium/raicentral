"""RAI-WP27: Helm chart + Terraform reproducible deploy, secrets, upgrades, smoke."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
CHART = REPO / "deploy" / "helm" / "rai-control-plane"
TF_MODULE = REPO / "deploy" / "terraform" / "rai-control-plane"
TF_EXAMPLE = TF_MODULE / "examples" / "generic-k8s"
SMOKE = REPO / "scripts" / "ops" / "helm_smoke.sh"
K8S_DOC = REPO / "docs" / "deployment" / "kubernetes.md"
TF_DOC = REPO / "docs" / "deployment" / "terraform.md"

SECRET_KEY_NAMES = (
    "JWT_SECRET_KEY",
    "EVIDENCE_ENCRYPTION_KEY",
    "DATABASE_URL",
    "POSTGRES_PASSWORD",
    "ADMIN_BOOTSTRAP_PASSWORD",
)


def _helm() -> str | None:
    return shutil.which("helm")


def _terraform() -> str | None:
    return shutil.which("terraform")


def test_chart_and_docs_exist() -> None:
    assert (CHART / "Chart.yaml").is_file()
    assert (CHART / "values.yaml").is_file()
    assert (CHART / "values-ha.yaml").is_file()
    assert (CHART / "values-smoke.yaml").is_file()
    assert (CHART / "templates" / "migration-job.yaml").is_file()
    assert (CHART / "templates" / "configmap.yaml").is_file()
    assert (CHART / "templates" / "secret.yaml").is_file()
    assert SMOKE.is_file()
    assert K8S_DOC.is_file()
    assert TF_DOC.is_file()
    assert (TF_MODULE / "main.tf").is_file()
    assert (TF_EXAMPLE / "main.tf").is_file()


def test_committed_values_have_no_plaintext_secrets() -> None:
    """Negative: values.yaml / values-ha.yaml must not embed credential material."""
    for path in (CHART / "values.yaml", CHART / "values-ha.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert (
            data.get("secrets", {}).get("create") in (False, None)
            or path.name != "values.yaml"
        )
        secrets_data = (data.get("secrets") or {}).get("data") or {}
        assert secrets_data == {}, f"{path.name} must not ship secrets.data"
        text = path.read_text(encoding="utf-8")
        for key in SECRET_KEY_NAMES:
            # Allow key *names* under secrets.keys / comments, not assignments with values.
            for match in re.finditer(rf"{key}\s*:\s*(\S+)", text):
                value = match.group(1).strip().strip("\"'")
                if value in {"", ">", "|"}:
                    continue
                # Structural key path under secrets.keys maps name -> env key name.
                if "secrets:" in text[max(0, match.start() - 200) : match.start()]:
                    # jwtSecretKey: JWT_SECRET_KEY style (value is a key name, not a secret)
                    if re.fullmatch(r"[A-Z0-9_]+", value):
                        continue
                pytest.fail(f"{path.name} appears to set {key} to {value!r}")


def test_default_secrets_create_is_false() -> None:
    data = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    assert data["secrets"]["create"] is False
    assert data["migration"]["enabled"] is True


def test_migration_job_is_pre_upgrade_hook() -> None:
    text = (CHART / "templates" / "migration-job.yaml").read_text(encoding="utf-8")
    assert "pre-upgrade" in text
    assert "alembic" in text
    assert "upgrade" in text
    assert "secretKeyRef" in text


def test_deployment_uses_secret_key_refs_not_plain_jwt() -> None:
    text = (CHART / "templates" / "deployment.yaml").read_text(encoding="utf-8")
    assert "secretKeyRef" in text
    assert "JWT_SECRET_KEY" in text
    assert "EVIDENCE_ENCRYPTION_KEY" in text
    assert "DATABASE_URL" in text
    # No plaintext value assignment for JWT in the template.
    assert not re.search(r"name:\s*JWT_SECRET_KEY\s*\n\s*value:", text)


def test_k8s_and_tf_docs_cover_acceptance() -> None:
    k8s = K8S_DOC.read_text(encoding="utf-8").lower()
    for needle in ("secret", "upgrade", "helm", "smoke", "alembic", "ready"):
        assert needle in k8s
    tf = TF_DOC.read_text(encoding="utf-8").lower()
    for needle in ("terraform", "helm_release", "existing_secret", "validate"):
        assert needle in tf


def test_helm_lint_and_template_smoke() -> None:
    helm = _helm()
    if helm is None:
        pytest.skip("helm not installed")
    lint = subprocess.run(
        [
            helm,
            "lint",
            str(CHART),
            "-f",
            str(CHART / "values.yaml"),
            "-f",
            str(CHART / "values-smoke.yaml"),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert lint.returncode == 0, lint.stderr or lint.stdout

    rendered = subprocess.run(
        [
            helm,
            "template",
            "smoke",
            str(CHART),
            "-f",
            str(CHART / "values.yaml"),
            "-f",
            str(CHART / "values-smoke.yaml"),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert rendered.returncode == 0, rendered.stderr or rendered.stdout
    out = rendered.stdout
    assert "kind: Deployment" in out
    assert "kind: ConfigMap" in out
    assert "kind: Job" in out
    assert "kind: Ingress" in out
    assert "rai-smoke-secrets" in out
    assert "path: /health" in out
    assert "path: /ready" in out
    assert "pre-upgrade" in out
    assert "alembic" in out
    # Negative: JWT must come from secretKeyRef
    assert "name: JWT_SECRET_KEY" in out
    jwt_block = out.split("name: JWT_SECRET_KEY", 1)[1][:240]
    assert "secretKeyRef" in jwt_block
    assert "valueFrom:" in jwt_block
    assert re.search(r"^\s+value:", jwt_block, re.MULTILINE) is None


def test_helm_fails_closed_without_secret_ref() -> None:
    """Negative: missing secret refs with create=false must fail template."""
    helm = _helm()
    if helm is None:
        pytest.skip("helm not installed")
    # Override both secret sources empty.
    result = subprocess.run(
        [
            helm,
            "template",
            "nosecret",
            str(CHART),
            "-f",
            str(CHART / "values.yaml"),
            "--set",
            "secrets.create=false",
            "--set",
            "secrets.existingSecret=",
            "--set",
            "postgresql.existingSecret=",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    combined = (result.stderr or "") + (result.stdout or "")
    assert "existingSecret" in combined or "fail" in combined.lower()


def test_helm_smoke_script() -> None:
    helm = _helm()
    if helm is None:
        pytest.skip("helm not installed")
    result = subprocess.run(
        ["bash", str(SMOKE)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "helm smoke OK" in result.stdout


def test_terraform_module_and_example_validate() -> None:
    terraform = _terraform()
    if terraform is None:
        pytest.skip("terraform not installed")

    # Module files must reference helm_release and secret name variable.
    main_tf = (TF_MODULE / "main.tf").read_text(encoding="utf-8")
    assert "helm_release" in main_tf
    assert "existing_secret_name" in (TF_MODULE / "variables.tf").read_text(
        encoding="utf-8"
    )
    assert (
        "password"
        not in (TF_MODULE / "variables.tf").read_text(encoding="utf-8").lower()
    )

    init = subprocess.run(
        [terraform, "init", "-backend=false", "-input=false"],
        cwd=TF_EXAMPLE,
        capture_output=True,
        text=True,
        check=False,
    )
    assert init.returncode == 0, init.stderr or init.stdout
    validate = subprocess.run(
        [terraform, "validate"],
        cwd=TF_EXAMPLE,
        capture_output=True,
        text=True,
        check=False,
    )
    assert validate.returncode == 0, validate.stderr or validate.stdout


def test_runtime_worker_has_no_api_token_and_requests_storage() -> None:
    template = (CHART / "templates" / "runtime-worker.yaml").read_text()
    assert "automountServiceAccountToken: false" in template
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert values["runtimeWorker"]["resources"]["requests"]["ephemeral-storage"]
