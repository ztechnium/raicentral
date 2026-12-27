"""The .env templates list every setting, explain it, and hold nothing obsolete."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from rai_gateway.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ".env.example"
PRODUCTION = ".env.production.example"
LINE = re.compile(r"(# )?([A-Z][A-Z0-9_]+)=(.*)")

# Used by tests, or an internal detail. Operators never set them.
INTERNAL = {
    "ONBOARDING_DISCOVERY_FIXTURE",
    "ONBOARDING_GOVERNANCE_FIXTURE",
    "ONBOARDING_MULTIPART_OVERHEAD_BYTES",
}
# Read by a library or built from a name, so no source file spells them out.
READ_ELSEWHERE = {
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "COMPOSE_FILE",
    "ONBOARDING_AI_KEY_PRIMARY",
}


def _entries(name: str) -> list[tuple[bool, str, str]]:
    """``(active, key, value)`` for each setting line, commented ones included."""
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    found = [LINE.fullmatch(line) for line in lines]
    return [(not m[1], m[2], m[3]) for m in found if m and m[2] != "KEY"]


def _source() -> str:
    files = [
        path
        for path in (ROOT / "src").rglob("*.py")
        if path != ROOT / "src/rai_gateway/core/config.py"
    ]
    files += ROOT.glob("docker-compose*.yml")
    return "\n".join(path.read_text(encoding="utf-8") for path in files)


def _load(name: str, path: Path, monkeypatch) -> Settings:
    for key in Settings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
    return Settings(_env_file=path)


def test_production_template_lists_every_setting():
    listed = {key for _, key, _ in _entries(PRODUCTION)}
    settings = {key.upper() for key in Settings.model_fields}

    assert settings - listed - INTERNAL == set()


@pytest.mark.parametrize("name", [LOCAL, PRODUCTION])
def test_templates_hold_no_unknown_or_repeated_setting(name):
    keys = [key for _, key, _ in _entries(name)]
    settings = {key.upper() for key in Settings.model_fields}
    source = _source()

    assert sorted(keys) == sorted(set(keys))
    unknown = {
        key
        for key in set(keys) - settings - READ_ELSEWHERE
        if not re.search(rf"\b{key}\b", source)
    }
    assert unknown == set()


def test_every_setting_is_used():
    """A setting that nothing reads misleads whoever sets it."""
    words = set(re.findall(r"\w+", _source()))
    config = (ROOT / "src/rai_gateway/core/config.py").read_text(encoding="utf-8")

    unused = {
        key
        for key in Settings.model_fields
        if key not in words and f"self.{key}" not in config
    }
    assert unused == set()


@pytest.mark.parametrize("name", [LOCAL, PRODUCTION])
def test_commented_values_are_the_defaults(name, tmp_path, monkeypatch):
    shown = {
        key: value
        for active, key, value in _entries(name)
        if not active and value and key.lower() in Settings.model_fields
    }
    env = tmp_path / "env"
    env.write_text("\n".join(f"{k}={v}" for k, v in shown.items()), encoding="utf-8")
    loaded = _load(name, env, monkeypatch)

    wrong = {
        key: value
        for key, value in shown.items()
        if getattr(loaded, key.lower()) != Settings.model_fields[key.lower()].default
    }
    assert wrong == {}


@pytest.mark.parametrize("name", [LOCAL, PRODUCTION])
def test_templates_load(name, monkeypatch):
    loaded = _load(name, ROOT / name, monkeypatch)

    assert loaded.environment == ("production" if name == PRODUCTION else "development")


def test_production_template_passes_the_startup_check(monkeypatch):
    """Once the secrets are filled in, the server starts without errors."""
    from rai_gateway.core import security_config

    loaded = _load(PRODUCTION, ROOT / PRODUCTION, monkeypatch)
    loaded.jwt_secret_key = "j" * 64
    loaded.evidence_encryption_key = "e" * 64
    monkeypatch.setattr(security_config, "settings", loaded)

    errors, _ = security_config.validate_production_security()
    assert errors == []


@pytest.mark.parametrize("name", [LOCAL, PRODUCTION])
def test_each_group_of_settings_is_explained(name):
    """Settings that follow each other share the comment above them."""
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines):
        previous = lines[number - 1] if number else ""
        if not LINE.fullmatch(line) or LINE.fullmatch(previous):
            continue
        described = previous.startswith("# ") and not previous.startswith("# ---")
        assert described, f"{name}:{number + 1} has no description"
