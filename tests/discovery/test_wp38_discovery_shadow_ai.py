"""RAI-WP38: SDK/manual inventory + bypass discovery with coverage limits."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from rai_gateway.discovery.domain import DiscoveryFindingType, DiscoverySource
from rai_gateway.discovery.errors import DiscoveryLimitError, DiscoveryNotFoundError
from rai_gateway.discovery.service import DiscoveryService
from rai_gateway.models.network_bypass import ObservedConnectionEvent


@pytest.fixture()
def discovery(db_session) -> DiscoveryService:
    return DiscoveryService(db_session)


def test_manual_and_sdk_inventory_upsert(discovery: DiscoveryService):
    manual = discovery.upsert_inventory_item(
        asset_key="manual:openai:chat",
        name="OpenAI Chat (manual)",
        source=DiscoverySource.MANUAL.value,
        created_by="tester",
        provider="OPENAI",
        destination_hostname="api.openai.com",
    )
    assert manual["source"] == DiscoverySource.MANUAL.value
    assert manual["status"] == "DISCOVERED"

    sdk = discovery.upsert_inventory_item(
        asset_key="sdk:anthropic:claude",
        name="Claude via SDK",
        source=DiscoverySource.SDK.value,
        created_by="sdk-agent",
        provider="ANTHROPIC",
        destination_hostname="api.anthropic.com",
    )
    assert sdk["source"] == DiscoverySource.SDK.value

    items = discovery.list_inventory()
    keys = {i["asset_key"] for i in items}
    assert "manual:openai:chat" in keys
    assert "sdk:anthropic:claude" in keys


def test_get_inventory_unknown_negative(discovery: DiscoveryService):
    with pytest.raises(DiscoveryNotFoundError):
        discovery.get_inventory_item(uuid4())


def test_bypass_scan_creates_findings_with_coverage_limit(
    discovery: DiscoveryService, db_session
):
    # Seed more bypass events than the scan finding limit.
    for i in range(5):
        db_session.add(
            ObservedConnectionEvent(
                observed_at=datetime(2026, 12, 15, 10, i, tzinfo=timezone.utc),
                destination_hostname=f"api.provider{i}.example",
                gateway_used=False,
                provider_guess=f"PROVIDER_{i}",
                action="OBSERVED",
                classifier_version="test",
                dedup_key=f"wp38-dedup-{i}-{uuid4().hex}",
                bypass_detected=True,
                collector_source="test",
            )
        )
    db_session.commit()

    result = discovery.run_bypass_scan(
        created_by="tester", max_inventory=10, max_findings=2
    )
    assert result["findings_created"] == 2
    assert result["truncated"] is True
    assert result["max_findings"] == 2

    findings = discovery.list_findings()
    assert len(findings) >= 2
    assert all(
        f["finding_type"] == DiscoveryFindingType.BYPASS_EGRESS.value for f in findings
    )

    # Drain remaining events, then a further scan must be idempotent.
    discovery.run_bypass_scan(created_by="tester", max_inventory=10, max_findings=10)
    again = discovery.run_bypass_scan(
        created_by="tester", max_inventory=10, max_findings=10
    )
    assert again["findings_created"] == 0
    assert again["truncated"] is False


def test_inventory_absolute_limit_negative(
    discovery: DiscoveryService, db_session, monkeypatch
):
    import rai_gateway.discovery.service as svc_mod
    from rai_gateway.models.discovery import DiscoveryInventoryItem

    current = db_session.query(DiscoveryInventoryItem).count()
    monkeypatch.setattr(svc_mod, "ABSOLUTE_MAX_INVENTORY", current + 1)
    discovery.upsert_inventory_item(
        asset_key=f"only-one-{uuid4().hex[:8]}",
        name="One",
        source=DiscoverySource.MANUAL.value,
        created_by="tester",
    )
    with pytest.raises(DiscoveryLimitError):
        discovery.upsert_inventory_item(
            asset_key=f"two-{uuid4().hex[:8]}",
            name="Two",
            source=DiscoverySource.SDK.value,
            created_by="tester",
        )
