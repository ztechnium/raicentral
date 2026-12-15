"""Domain constants for runtime sandbox and peer trust (RAI-WP64)."""

from __future__ import annotations

from enum import StrEnum


class SandboxSessionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    REVOKED = "REVOKED"


class PeerTrustResult(StrEnum):
    TRUSTED = "TRUSTED"
    DENIED = "DENIED"


class AuthorizeDecision(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"


class EscapeClass(StrEnum):
    PATH_ESCAPE = "PATH_ESCAPE"
    NETWORK_ESCAPE = "NETWORK_ESCAPE"
    SHELL_ESCAPE = "SHELL_ESCAPE"
    ENV_ESCAPE = "ENV_ESCAPE"
    PROCESS_ESCAPE = "PROCESS_ESCAPE"
    NONE = "NONE"


class ActionKind(StrEnum):
    FILE_READ = "FILE_READ"
    FILE_WRITE = "FILE_WRITE"
    NETWORK = "NETWORK"
    SHELL = "SHELL"
    ENV_READ = "ENV_READ"
    PROCESS = "PROCESS"
    OTHER = "OTHER"


class PeerTrustReason(StrEnum):
    BOTH_ACTIVE = "BOTH_ACTIVE"
    IDENTITY_NOT_FOUND = "IDENTITY_NOT_FOUND"
    IDENTITY_NOT_ACTIVE = "IDENTITY_NOT_ACTIVE"
    ATTESTATION_BYPASS = "ATTESTATION_BYPASS"
    KILL_SWITCH = "KILL_SWITCH"
    SAME_IDENTITY = "SAME_IDENTITY"


class DenyReason(StrEnum):
    KILL_SWITCH = "KILL_SWITCH"
    SESSION_INACTIVE = "SESSION_INACTIVE"
    IDENTITY_NOT_ACTIVE = "IDENTITY_NOT_ACTIVE"
    IDENTITY_NOT_FOUND = "IDENTITY_NOT_FOUND"
    PROFILE_NOT_FOUND = "PROFILE_NOT_FOUND"
    PATH_ESCAPE = "PATH_ESCAPE"
    NETWORK_ESCAPE = "NETWORK_ESCAPE"
    SHELL_ESCAPE = "SHELL_ESCAPE"
    ENV_ESCAPE = "ENV_ESCAPE"
    PROCESS_ESCAPE = "PROCESS_ESCAPE"
    UNKNOWN_ACTION = "UNKNOWN_ACTION"


# Default profile constraints for isolated execution
DEFAULT_CONSTRAINTS: dict = {
    "allowed_path_roots": ["/sandbox"],
    "network_mode": "ALLOWLIST",
    "network_allowlist": [],
    "allow_shell": False,
    "allow_env_read": False,
    "allow_process": False,
}
