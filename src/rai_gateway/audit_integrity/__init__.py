"""Tamper-evident audit trail (RAI-WP11)."""

from rai_gateway.audit_integrity.canonical import (
    GENESIS_HASH,
    canonical_payload_hash,
    chain_entry_hash,
)
from rai_gateway.audit_integrity.service import AuditIntegrityService
from rai_gateway.audit_integrity.verifier import (
    ChainVerifyResult,
    VerifyIssue,
    verify_chain,
    verify_checkpoint,
)

__all__ = [
    "GENESIS_HASH",
    "AuditIntegrityService",
    "ChainVerifyResult",
    "VerifyIssue",
    "canonical_payload_hash",
    "chain_entry_hash",
    "verify_chain",
    "verify_checkpoint",
]
