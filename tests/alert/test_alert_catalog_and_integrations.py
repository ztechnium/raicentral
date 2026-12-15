"""Alert catalog matching and integration service."""

from __future__ import annotations

import json
import socket
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from rai_gateway.alert_integrations.providers import build_delivery
from rai_gateway.alert_integrations.service import AlertIntegrationService
from rai_gateway.core.config import settings
from rai_gateway.events.alert_catalog import (
    ENFORCEMENT_DENY,
    RISK_FINDING_CREATED,
    any_subscription_matches,
    event_type_matches,
)
from rai_gateway.models.productization import WebhookDelivery
from rai_gateway.sdk import webhooks
from rai_gateway.sdk.webhooks import WebhookService


def test_whatsapp_meta_cloud_api_delivery() -> None:
    url, headers, body = build_delivery(
        "whatsapp",
        event_type="enforcement.deny",
        payload={"enforcement_decision": "DENY", "reason_code": "POLICY"},
        config={
            "access_token": "meta-test-token",
            "phone_number_id": "987654321",
            "recipient_phone": "+15551234567",
        },
    )
    assert "graph.facebook.com" in url
    assert url.endswith("/987654321/messages")
    assert headers["Authorization"] == "Bearer meta-test-token"
    data = json.loads(body)
    assert data["messaging_product"] == "whatsapp"
    assert data["to"] == "15551234567"


def test_event_type_wildcards() -> None:
    assert event_type_matches("enforcement.*", ENFORCEMENT_DENY)
    assert event_type_matches("approval.*", "approval.requested")
    assert not event_type_matches("enforcement.deny", RISK_FINDING_CREATED)
    assert any_subscription_matches(
        ["enforcement.*", "risk.finding.created"], ENFORCEMENT_DENY
    )


def test_create_integration_and_list(db_session, monkeypatch) -> None:
    # `.test` hosts never resolve. Resolve this one to a public address so the
    # SSRF check in validate_webhook_url still runs, without real DNS.
    public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
    monkeypatch.setattr(webhooks.socket, "getaddrinfo", lambda *a, **k: public)
    svc = AlertIntegrationService(db_session)
    row = svc.create_integration(
        name="Ops Slack",
        provider="slack",
        event_types=["enforcement.*"],
        config={"webhook_url": "https://hooks.example.test/slack"},
        custom_headers={"X-Test": "1"},
        created_by="tester",
    )
    assert row["provider"] == "slack"
    listed = svc.list_integrations()
    assert any(i["id"] == row["id"] for i in listed)


@pytest.mark.parametrize("fails,expected", [(False, "DELIVERED"), (True, "FAILED")])
def test_broadcast_records_last_event(db_session, monkeypatch, fails, expected) -> None:
    def deliver(self, row, **kwargs):
        if fails:
            raise RuntimeError("boom")

    monkeypatch.setattr(AlertIntegrationService, "_deliver_one", deliver)
    svc = AlertIntegrationService(db_session)
    created = svc.create_integration(
        name=f"Last event {expected}",
        provider="slack",
        event_types=["enforcement.*"],
        config={},
        custom_headers=None,
        created_by="tester",
    )
    assert created["last_event_at"] is None

    svc.broadcast(event_type=ENFORCEMENT_DENY, payload={}, event_id="evt-1")

    row = next(i for i in svc.list_integrations() if i["id"] == created["id"])
    assert row["last_event_status"] == expected
    assert row["last_event_at"]


def test_list_endpoints_reports_latest_delivery(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "webhook_allow_private_hosts", True)
    svc = WebhookService(db_session)
    endpoint, _secret = svc.create_endpoint(
        name="Latest delivery",
        url="https://hooks.example.test/latest",
        event_types=["enforcement.*"],
        created_by="tester",
    )
    older = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for offset, status in ((0, "DELIVERED"), (1, "DEAD_LETTER")):
        db_session.add(
            WebhookDelivery(
                endpoint_id=uuid.UUID(endpoint["id"]),
                event_type=ENFORCEMENT_DENY,
                event_id=f"evt-{offset}",
                payload={},
                status=status,
                created_at=older + timedelta(days=offset),
            )
        )
    db_session.flush()

    row = next(i for i in svc.list_endpoints() if i["id"] == endpoint["id"])
    assert row["last_event_status"] == "DEAD_LETTER"
    assert row["last_event_at"].startswith("2026-01-02")


def test_create_integration_rejects_unknown_provider(db_session) -> None:
    svc = AlertIntegrationService(db_session)
    with pytest.raises(Exception):
        svc.create_integration(
            name="Bad",
            provider="pagerduty",
            event_types=["*"],
            config={},
            custom_headers=None,
            created_by="tester",
        )


def test_slack_delivery_includes_finding_and_trajectory_links(monkeypatch):
    from rai_gateway.core.config import settings

    monkeypatch.setattr(settings, "app_public_url", "https://rai.example.com/")
    payload = {
        "finding_id": "f1",
        "trajectory_id": "t1",
        "ai_system_id": "s1",
        "title": "Policy denial",
    }
    _url, _headers, body = build_delivery(
        "slack",
        event_type="risk.finding.created",
        payload=payload,
        config={"webhook_url": "https://hooks.slack.com/services/x"},
    )
    text = body.decode()
    assert "https://rai.example.com/runtime/trajectories/t1" in text
    assert "https://rai.example.com/risk/findings?finding_id=f1&ai_system_id=s1" in text
    json.loads(text)


_APPROVAL_PAYLOAD = {
    "approval_request_id": "11111111-1111-1111-1111-111111111111",
    "status": "PENDING",
    "human_summary": "Refund Agent wants to Request refund of SAR 750 for order-1",
}
_APPROVAL_URL = (
    "https://console.example.com/governance/approvals/"
    "11111111-1111-1111-1111-111111111111"
)


@pytest.fixture
def public_console(monkeypatch):
    monkeypatch.setattr(settings, "app_public_url", "https://console.example.com")


def test_slack_approval_uses_url_buttons(public_console) -> None:
    _, _, body = build_delivery(
        "slack",
        event_type="approval.requested",
        payload=_APPROVAL_PAYLOAD,
        config={"webhook_url": "https://hooks.example.test/slack"},
    )
    data = json.loads(body)
    assert "SAR 750" in data["text"]
    actions = [b for b in data["blocks"] if b["type"] == "actions"]
    assert len(actions) == 1
    button = actions[0]["elements"][0]
    assert button["url"] == _APPROVAL_URL
    assert button["text"]["text"] == "Review & decide"


def test_approval_followup_events_say_view_request(public_console) -> None:
    _, _, body = build_delivery(
        "slack",
        event_type="approval.approved",
        payload={**_APPROVAL_PAYLOAD, "status": "APPROVED"},
        config={"webhook_url": "https://hooks.example.test/slack"},
    )
    button = next(b for b in json.loads(body)["blocks"] if b["type"] == "actions")[
        "elements"
    ][0]
    assert button["text"]["text"] == "View request"
    assert "style" not in button


def test_telegram_approval_button_only_for_public_console(
    public_console, monkeypatch
) -> None:
    cfg = {"bot_token": "t", "chat_id": "42"}
    _, _, body = build_delivery(
        "telegram",
        event_type="approval.requested",
        payload=_APPROVAL_PAYLOAD,
        config=cfg,
    )
    data = json.loads(body)
    assert data["reply_markup"]["inline_keyboard"][0][0]["url"] == _APPROVAL_URL

    # Telegram rejects localhost buttons: fall back to a plain text link.
    monkeypatch.setattr(settings, "app_public_url", "http://localhost:3000")
    _, _, body = build_delivery(
        "telegram",
        event_type="approval.requested",
        payload=_APPROVAL_PAYLOAD,
        config=cfg,
    )
    data = json.loads(body)
    assert "reply_markup" not in data
    assert "http://localhost:3000/governance/approvals/" in data["text"]


def test_teams_whatsapp_discord_and_generic_carry_the_link(public_console) -> None:
    teams = json.loads(
        build_delivery(
            "microsoft_teams",
            event_type="approval.requested",
            payload=_APPROVAL_PAYLOAD,
            config={"webhook_url": "https://hooks.example.test/t"},
        )[2]
    )
    assert teams["potentialAction"][0]["targets"][0]["uri"] == _APPROVAL_URL

    wa = json.loads(
        build_delivery(
            "whatsapp",
            event_type="approval.requested",
            payload=_APPROVAL_PAYLOAD,
            config={
                "access_token": "x",
                "phone_number_id": "1",
                "recipient_phone": "+15551234567",
            },
        )[2]
    )
    assert _APPROVAL_URL in wa["text"]["body"]

    discord = json.loads(
        build_delivery(
            "discord",
            event_type="approval.requested",
            payload=_APPROVAL_PAYLOAD,
            config={"webhook_url": "https://hooks.example.test/d"},
        )[2]
    )
    assert _APPROVAL_URL in discord["content"]

    generic = json.loads(
        build_delivery(
            "jira",
            event_type="approval.requested",
            payload=_APPROVAL_PAYLOAD,
            config={"webhook_url": "https://hooks.example.test/j"},
        )[2]
    )
    assert generic["links"] == [{"label": "Review & decide", "url": _APPROVAL_URL}]


def test_non_approval_slack_events_keep_link_section(public_console) -> None:
    _, _, body = build_delivery(
        "slack",
        event_type="enforcement.deny",
        payload={"trajectory_id": "t-1", "enforcement_decision": "DENY"},
        config={"webhook_url": "https://hooks.example.test/slack"},
    )
    blocks = json.loads(body)["blocks"]
    assert not any(b["type"] == "actions" for b in blocks)
    assert any("Trajectory" in b.get("text", {}).get("text", "") for b in blocks)
