"""Typosquatting detection for MCP tool names."""

from __future__ import annotations

from rai_gateway.mcp_security.domain import (
    McpFindingCode,
    McpFindingSeverity,
    McpSecurityFinding,
)


def _normalize(name: str) -> str:
    return (
        name.strip()
        .lower()
        .replace("_", "")
        .replace("-", "")
        .replace(".", "")
        .replace("/", "")
    )


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        for j, cb in enumerate(b, start=1):
            ins = cur[j - 1] + 1
            delete = prev[j] + 1
            sub = prev[j - 1] + (0 if ca == cb else 1)
            cur.append(min(ins, delete, sub))
        prev = cur
    return prev[-1]


def find_typosquat(
    candidate: str,
    trusted_names: list[str],
    *,
    max_distance: int = 2,
) -> McpSecurityFinding | None:
    """Return a finding when candidate is a near-miss of a trusted name (not exact)."""
    cand_norm = _normalize(candidate)
    if not cand_norm:
        return None
    trusted_norm = {_normalize(t): t for t in trusted_names if t}
    if cand_norm in trusted_norm:
        return None
    best: tuple[int, str] | None = None
    for norm, original in trusted_norm.items():
        dist = levenshtein(cand_norm, norm)
        # Require meaningful similarity relative to length.
        if dist == 0:
            continue
        if dist <= max_distance and len(norm) >= 4:
            if best is None or dist < best[0]:
                best = (dist, original)
    if best is None:
        return None
    return McpSecurityFinding(
        code=McpFindingCode.TYPOSQUAT.value,
        severity=McpFindingSeverity.HIGH.value,
        message="Tool name is confusingly similar to a trusted catalog tool",
        details={
            "candidate": candidate,
            "trusted": best[1],
            "distance": best[0],
        },
    )
