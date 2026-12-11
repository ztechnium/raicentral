"""Static guards proving Core governance stays license-ungated."""

from __future__ import annotations

import ast
from pathlib import Path

# Packages that must never import licensing / entitlement gates for ALLOW/DENY.
CORE_UNGATED_MODULES = (
    "rai_gateway.runtime_enforcement",
    "rai_gateway.message_interception",
    "rai_gateway.delegation_interception",
    "rai_gateway.policy",
)

FORBIDDEN_IMPORT_ROOTS = (
    "rai_gateway.licensing",
    "rai_gateway.extensions.entitlements",
    "rai_gateway.extensions.deps",
)


def _iter_py_files(package_dir: Path) -> list[Path]:
    if not package_dir.is_dir():
        return []
    return sorted(p for p in package_dir.rglob("*.py") if p.is_file())


def _imports_in_file(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                found.add(node.module)
    return found


def core_paths_import_licensing(
    *,
    src_root: Path,
) -> dict[str, list[str]]:
    """Return map of core package → forbidden imports found."""
    violations: dict[str, list[str]] = {}
    for module in CORE_UNGATED_MODULES:
        rel = Path(*module.split("."))
        package_dir = src_root / rel
        bad: list[str] = []
        for py in _iter_py_files(package_dir):
            for imp in _imports_in_file(py):
                if any(
                    imp == root or imp.startswith(root + ".")
                    for root in FORBIDDEN_IMPORT_ROOTS
                ):
                    bad.append(f"{py.relative_to(src_root)}:{imp}")
        if bad:
            violations[module] = bad
    return violations


def assert_core_paths_ungated(*, src_root: Path) -> None:
    violations = core_paths_import_licensing(src_root=src_root)
    if violations:
        raise AssertionError(
            "Core governance packages must not import licensing gates: "
            f"{violations}"
        )
