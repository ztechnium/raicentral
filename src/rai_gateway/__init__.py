"""Responsible AI Gateway - Core package initialization."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version

try:
    # Single source of truth: the version in pyproject.toml, as installed.
    __version__ = _package_version("rai-gateway")
except PackageNotFoundError:  # pragma: no cover - source tree without an install
    __version__ = "1.0.1"
