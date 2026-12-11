"""Versioned Agent Control Specification constants (RAI-WP16)."""

from __future__ import annotations

from dataclasses import dataclass

from rai_gateway.core.errors import ErrorCode, RaiException

ACS_SPEC_ID = "rai.agent_control"
ACS_VERSION = "1.0.0"
ACS_SUPPORTED_VERSIONS = frozenset({"1.0.0"})
ACS_MIN_COMPATIBLE_MAJOR = 1
ACS_MAX_COMPATIBLE_MAJOR = 1

# Operations defined by ACS v1.
ACS_OPERATIONS = frozenset({"MESSAGE", "HANDOFF", "TOOL_HOOK"})


@dataclass(frozen=True)
class AcsNegotiation:
    requested: str
    selected: str
    compatible: bool


def _parse_major(version: str) -> int:
    major_s = (version or "").strip().split(".", 1)[0]
    if not major_s.isdigit():
        raise RaiException(
            error_code=ErrorCode.INVALID_REQUEST,
            message="Invalid ACS version",
            details={"acs_version": version},
        )
    return int(major_s)


def negotiate_acs_version(requested: str | None) -> AcsNegotiation:
    """Select a supported ACS version or fail closed.

    Exact matches in ``ACS_SUPPORTED_VERSIONS`` win. Otherwise major-compatible
    requests within [min,max] major map to the current ``ACS_VERSION``.
    """
    req = (requested or ACS_VERSION).strip()
    if req in ACS_SUPPORTED_VERSIONS:
        return AcsNegotiation(requested=req, selected=req, compatible=True)

    major = _parse_major(req)
    if ACS_MIN_COMPATIBLE_MAJOR <= major <= ACS_MAX_COMPATIBLE_MAJOR:
        return AcsNegotiation(
            requested=req, selected=ACS_VERSION, compatible=True
        )

    raise RaiException(
        error_code=ErrorCode.INVALID_REQUEST,
        message="Unsupported ACS version",
        details={
            "requested": req,
            "supported": sorted(ACS_SUPPORTED_VERSIONS),
            "spec_id": ACS_SPEC_ID,
        },
    )
