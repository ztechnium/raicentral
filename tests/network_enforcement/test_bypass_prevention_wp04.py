"""RAI-WP04: network/resource boundary, direct-access proof, fail-closed negatives."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from rai_gateway.network_enforcement.boundary_proof import (
    prove_enforce_fail_closed_matrix,
    prove_nftables_enforce_drops_direct_https,
    prove_workload_network_policy_denies_unrestricted_egress,
)
from rai_gateway.network_enforcement.bypass_rules import evaluate_bypass
from rai_gateway.network_enforcement.deployment_modes import (
    GatewayNetworkRolloutMode,
    gateway_network_rollout_mode,
)
from rai_gateway.network_enforcement.destination_classifier import classify_destination
from rai_gateway.network_enforcement.domain import (
    ObservedConnectionPayload,
    ProviderDestinationClass,
)
from rai_gateway.provider_gateway.production.fail_closed import (
    FailClosedDependency,
    FailClosedMatrix,
)
from rai_gateway.runtime_enforcement.gateway_action import GatewayEnforcementMode

REPO = Path(__file__).resolve().parents[2]
NE = REPO / "deploy" / "network-enforcement"
DOC = REPO / "docs" / "operations" / "BYPASS_PREVENTION.md"


def _payload(**kwargs) -> ObservedConnectionPayload:
    defaults = {
        "observed_at": datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc),
        "destination_hostname": "api.openai.com",
        "gateway_used": False,
        "runtime_identity_id": uuid4(),
    }
    defaults.update(kwargs)
    return ObservedConnectionPayload(**defaults)


def test_bypass_prevention_doc_covers_acceptance() -> None:
    text = DOC.read_text(encoding="utf-8").lower()
    for needle in (
        "network",
        "boundary",
        "direct",
        "fail-closed",
        "enforce",
        "bypass",
    ):
        assert needle in text


def test_reference_workload_network_policy_proves_deny_direct() -> None:
    yaml_text = (NE / "kubernetes" / "network-policy-workload.yaml").read_text(
        encoding="utf-8"
    )
    result = prove_workload_network_policy_denies_unrestricted_egress(yaml_text)
    assert result.ok, result.reason


def test_open_internet_network_policy_rejected() -> None:
    """Negative: unrestricted egress must fail the boundary proof."""
    bad = """
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: open
spec:
  policyTypes: [Egress]
  egress:
    - to:
        - ipBlock:
            cidr: 0.0.0.0/0
      ports:
        - protocol: TCP
          port: 443
"""
    result = prove_workload_network_policy_denies_unrestricted_egress(bad)
    assert not result.ok
    assert "unrestricted" in result.reason


def test_reference_nftables_proves_drop_direct_https() -> None:
    nft = (NE / "linux" / "nftables" / "rai-egress-enforce.nft").read_text(
        encoding="utf-8"
    )
    result = prove_nftables_enforce_drops_direct_https(nft)
    assert result.ok, result.reason


def test_nftables_without_drop_rejected() -> None:
    """Negative: accept-only HTTPS is not ENFORCE."""
    bad = """
table inet rai_egress {
  set rai_gateway { type ipv4_addr; elements = { 127.0.0.1 } }
  chain output {
    type filter hook output priority filter; policy accept;
    tcp dport 443 ip daddr @rai_gateway accept
  }
}
"""
    result = prove_nftables_enforce_drops_direct_https(bad)
    assert not result.ok


def test_direct_catalog_access_flagged_as_bypass() -> None:
    """Prove direct access path: catalog host + gateway_used=false."""
    for host, expected in (
        ("api.openai.com", ProviderDestinationClass.OPENAI),
        ("api.anthropic.com", ProviderDestinationClass.ANTHROPIC),
    ):
        provider = classify_destination(host)
        assert provider == expected
        evaluation = evaluate_bypass(
            _payload(destination_hostname=host, gateway_used=False),
            provider,
            authorized_providers=frozenset({expected.value}),
            rollout_mode=GatewayNetworkRolloutMode.ENFORCE,
        )
        assert evaluation.is_bypass
        assert evaluation.severity == "HIGH"


def test_gateway_path_not_treated_as_bypass() -> None:
    evaluation = evaluate_bypass(
        _payload(gateway_used=True),
        ProviderDestinationClass.OPENAI,
        authorized_providers=frozenset({"OPENAI"}),
        rollout_mode=GatewayNetworkRolloutMode.ENFORCE,
    )
    assert not evaluation.is_bypass


def test_non_ai_hostname_not_bypass() -> None:
    """Negative: ordinary SaaS hosts are not catalog AI bypass events."""
    host = "example.com"
    provider = classify_destination(host)
    assert provider is None
    evaluation = evaluate_bypass(_payload(destination_hostname=host), provider)
    assert not evaluation.is_bypass


def test_enforce_fail_closed_matrix_denies_critical_deps() -> None:
    result = prove_enforce_fail_closed_matrix()
    assert result.ok, result.reason


def test_observe_mode_does_not_deny_policy_outage() -> None:
    """Contrast: OBSERVE is softer; ENFORCE is the fail-closed guarantee."""
    observe = FailClosedMatrix(mode=GatewayEnforcementMode.OBSERVE)
    assert not observe.should_deny(FailClosedDependency.POLICY_SERVICE)
    enforce = FailClosedMatrix(mode=GatewayEnforcementMode.ENFORCE)
    assert enforce.should_deny(FailClosedDependency.POLICY_SERVICE)


def test_invalid_rollout_mode_fails_closed_to_enforce() -> None:
    assert (
        gateway_network_rollout_mode("not-a-mode") is GatewayNetworkRolloutMode.ENFORCE
    )


@pytest.mark.parametrize(
    "mode",
    [
        GatewayNetworkRolloutMode.OBSERVE,
        GatewayNetworkRolloutMode.WARN,
        GatewayNetworkRolloutMode.ENFORCE,
    ],
)
def test_direct_access_detected_in_all_rollout_modes(
    mode: GatewayNetworkRolloutMode,
) -> None:
    evaluation = evaluate_bypass(
        _payload(gateway_used=False),
        ProviderDestinationClass.OPENAI,
        authorized_providers=frozenset({"OPENAI"}),
        rollout_mode=mode,
    )
    assert evaluation.is_bypass
