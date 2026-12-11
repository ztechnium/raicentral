"""Static proofs that ENFORCE reference artifacts deny direct provider egress.

These helpers validate shipped NetworkPolicy / nftables text and the
gateway fail-closed matrix. They do not call a live cluster — operators still
run the curl drills in ``deploy/network-enforcement/ACCEPTANCE_TESTS.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rai_gateway.provider_gateway.production.fail_closed import (
    FailClosedDependency,
    FailClosedMatrix,
    FailClosedOutcome,
)
from rai_gateway.runtime_enforcement.gateway_action import GatewayEnforcementMode

# CIDRs / destinations that would undo ENFORCE deny-direct for workloads.
_UNRESTRICTED_EGRESS = (
    "0.0.0.0/0",
    "::/0",
    "0.0.0.0",
    "ipBlock:",  # any ipBlock on workload policy is suspicious for AI egress
)


@dataclass(frozen=True, slots=True)
class BoundaryProofResult:
    """Outcome of a static boundary check."""

    ok: bool
    reason: str


def prove_workload_network_policy_denies_unrestricted_egress(
    policy_yaml: str,
) -> BoundaryProofResult:
    """Require egress-only allowlist to the gateway; reject open internet egress."""
    text = policy_yaml.strip()
    if not text:
        return BoundaryProofResult(False, "empty NetworkPolicy")
    if "Egress" not in text or "policyTypes:" not in text:
        return BoundaryProofResult(False, "missing Egress policyTypes")
    if "port: 8000" not in text and "port: 443" not in text:
        return BoundaryProofResult(
            False, "workload policy must allow gateway port (8000) or HTTPS to gateway"
        )
    lowered = text.lower()
    for needle in _UNRESTRICTED_EGRESS:
        if needle.lower() in lowered:
            # Allow commenting about 0.0.0.0/0 as something to avoid.
            if needle.startswith("#"):
                continue
            # Only flag if it appears as a YAML value, not in a comment line.
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                if needle.lower() in stripped.lower():
                    return BoundaryProofResult(
                        False, f"unrestricted egress marker present: {needle}"
                    )
    if "enforcement-gateway" not in text and "rai-gateway" not in text:
        return BoundaryProofResult(
            False, "workload policy must target the enforcement gateway"
        )
    return BoundaryProofResult(True, "workload egress limited to gateway path")


def prove_nftables_enforce_drops_direct_https(nft_text: str) -> BoundaryProofResult:
    """Require an ENFORCE nftables rule that drops non-gateway TCP/443."""
    text = nft_text.strip()
    if not text:
        return BoundaryProofResult(False, "empty nftables config")
    if "tcp dport 443" not in text and "tcp dport { 443" not in text:
        return BoundaryProofResult(False, "missing TCP/443 match")
    if "drop" not in text:
        return BoundaryProofResult(False, "missing drop action for direct HTTPS")
    if "rai_gateway" not in text and "gateway" not in text.lower():
        return BoundaryProofResult(False, "missing gateway allow-set / exception")
    # Negative shape: accept-all without drop would fail above; also reject policy drop
    # replaced by accept on the same rule.
    if re.search(r"tcp dport 443[^\n]*accept", text):
        return BoundaryProofResult(False, "TCP/443 rule accepts instead of dropping")
    return BoundaryProofResult(True, "nftables drops direct HTTPS except gateway")


def prove_enforce_fail_closed_matrix(
    matrix: FailClosedMatrix | None = None,
) -> BoundaryProofResult:
    """ENFORCE must deny/fail when policy, authority, or receipts are unavailable."""
    m = matrix or FailClosedMatrix(mode=GatewayEnforcementMode.ENFORCE)
    if m.mode != GatewayEnforcementMode.ENFORCE:
        return BoundaryProofResult(False, f"expected ENFORCE mode, got {m.mode}")
    required = (
        FailClosedDependency.POLICY_SERVICE,
        FailClosedDependency.AUTHORITY,
        FailClosedDependency.RECEIPT_PERSISTENCE,
        FailClosedDependency.PROVIDER_CREDENTIAL,
    )
    for dep in required:
        if not m.should_deny(dep):
            return BoundaryProofResult(
                False, f"ENFORCE must deny/fail on {dep.value} outage"
            )
        outcome = m.resolve(dep)
        if outcome not in {FailClosedOutcome.DENY, FailClosedOutcome.FAIL}:
            return BoundaryProofResult(
                False, f"ENFORCE outcome for {dep.value} is {outcome.value}"
            )
    return BoundaryProofResult(True, "ENFORCE fail-closed matrix denies critical deps")
