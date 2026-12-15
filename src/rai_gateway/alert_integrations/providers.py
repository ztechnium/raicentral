"""Format outbound alert bodies per channel provider."""

from __future__ import annotations

import json
from typing import Any

SUPPORTED_PROVIDERS = frozenset(
    {
        "slack",
        "microsoft_teams",
        "discord",
        "telegram",
        "whatsapp",
        "jira",
        "trello",
        "clickup",
    }
)

# https://developers.facebook.com/docs/whatsapp/cloud-api
META_WHATSAPP_GRAPH_VERSION = "v21.0"

_PROVIDER_LABELS = {
    "slack": "Slack",
    "microsoft_teams": "Microsoft Teams",
    "discord": "Discord",
    "telegram": "Telegram",
    "whatsapp": "WhatsApp",
    "jira": "Jira",
    "trello": "Trello",
    "clickup": "ClickUp",
}


def provider_label(provider: str) -> str:
    return _PROVIDER_LABELS.get(provider, provider)


def _normalize_whatsapp_recipient(phone: str) -> str:
    """E.164 without leading + (Meta Cloud API ``to`` field)."""
    cleaned = phone.strip().replace(" ", "").replace("-", "")
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    if not cleaned.isdigit():
        raise ValueError("WhatsApp recipient must be an E.164 phone number")
    return cleaned


def _summary_text(event_type: str, payload: dict[str, Any]) -> str:
    decision = payload.get("enforcement_decision") or payload.get("status")
    title = payload.get("title") or payload.get("finding_type")
    parts = [f"[RaiCentral] {event_type}"]
    if decision:
        parts.append(f"decision={decision}")
    if title:
        parts.append(str(title))
    if payload.get("severity"):
        parts.append(f"severity={payload['severity']}")
    if payload.get("reason_code"):
        parts.append(f"reason={payload['reason_code']}")
    if payload.get("human_summary"):
        parts.append(str(payload["human_summary"]))
    return " · ".join(parts)


def build_links(payload: dict[str, Any], event_type: str = "") -> list[tuple[str, str]]:
    """Console deep links (label, absolute URL) for the ids present in ``payload``."""
    from urllib.parse import urlencode

    from rai_gateway.core.config import settings

    base = (settings.app_public_url or "").strip().rstrip("/")
    if not base:
        return []
    links: list[tuple[str, str]] = []
    if payload.get("finding_id"):
        query = {"finding_id": payload["finding_id"]}
        if payload.get("ai_system_id"):
            query["ai_system_id"] = payload["ai_system_id"]
        links.append(("Finding", f"{base}/risk/findings?{urlencode(query)}"))
    if payload.get("approval_request_id"):
        # Decisions stay in the console, where approver role checks, separation
        # of duties and step-up authentication are enforced.
        label = (
            "Review & decide" if event_type == "approval.requested" else "View request"
        )
        links.append(
            (
                label,
                f"{base}/governance/approvals/{payload['approval_request_id']}",
            )
        )
    if payload.get("trajectory_id"):
        links.append(
            ("Trajectory", f"{base}/runtime/trajectories/{payload['trajectory_id']}")
        )
    return links


def _is_public_url(url: str) -> bool:
    """Telegram rejects inline URL buttons that point at local or private hosts."""
    import ipaddress
    from urllib.parse import urlsplit

    host = (urlsplit(url).hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".local"):
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (addr.is_private or addr.is_loopback or addr.is_link_local)


def build_delivery(
    provider: str,
    *,
    event_type: str,
    payload: dict[str, Any],
    config: dict[str, Any],
) -> tuple[str, dict[str, str], bytes | None]:
    """Return (url, headers, body_bytes). body_bytes None means use default JSON envelope."""
    summary = _summary_text(event_type, payload)
    detail = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    is_approval = event_type.startswith("approval.")
    links = build_links(payload, event_type)
    link_lines = "\n".join(f"{label}: {url}" for label, url in links)

    headers: dict[str, str] = {"Content-Type": "application/json"}

    if provider == "whatsapp":
        access_token = (config.get("access_token") or "").strip()
        phone_number_id = (config.get("phone_number_id") or "").strip()
        recipient = (
            config.get("recipient_phone") or config.get("phone_number") or ""
        ).strip()
        if not access_token or not phone_number_id or not recipient:
            raise ValueError(
                "WhatsApp requires access_token, phone_number_id, and recipient_phone in config"
            )
        to = _normalize_whatsapp_recipient(recipient)
        url = (
            f"https://graph.facebook.com/{META_WHATSAPP_GRAPH_VERSION}/"
            f"{phone_number_id}/messages"
        )
        headers["Authorization"] = f"Bearer {access_token}"
        body = json.dumps(
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "text",
                "text": {
                    "preview_url": False,
                    "body": "\n".join(
                        part for part in (summary, link_lines, detail[:3000]) if part
                    ),
                },
            }
        ).encode()
        return url, headers, body

    webhook_url = (
        config.get("webhook_url") or config.get("incoming_webhook_url") or ""
    ).strip()
    if not webhook_url and provider != "telegram":
        raise ValueError(
            f"{provider_label(provider)} webhook URL is required in config"
        )

    if provider == "slack":
        blocks: list[dict[str, Any]] = [
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*{summary}*"}}
        ]
        if links and is_approval:
            # URL buttons open the console; they never decide in-channel.
            elements: list[dict[str, Any]] = [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": label},
                    "url": url,
                    "action_id": f"rai_link_{idx}",
                    **({"style": "primary"} if label == "Review & decide" else {}),
                }
                for idx, (label, url) in enumerate(links)
            ]
            blocks.append({"type": "actions", "elements": elements})
        elif links:
            link_text = "  |  ".join(f"<{url}|{label}>" for label, url in links)
            blocks.append(
                {"type": "section", "text": {"type": "mrkdwn", "text": link_text}}
            )
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"```{detail[:2800]}```"},
            }
        )
        body = json.dumps({"text": summary, "blocks": blocks}).encode()
        return webhook_url, headers, body

    if provider == "discord":
        body = json.dumps(
            {
                "content": "\n".join(
                    [summary[:1500]] + [f"[{label}]({url})" for label, url in links]
                )[:1900],
                "embeds": [{"description": detail[:4000]}],
            }
        ).encode()
        return webhook_url, headers, body

    if provider == "microsoft_teams":
        body = json.dumps(
            {
                "@type": "MessageCard",
                "@context": "https://schema.org/extensions",
                "summary": summary,
                "themeColor": "0078D4",
                "title": summary,
                "text": detail[:4000],
                **(
                    {
                        "potentialAction": [
                            {
                                "@type": "OpenUri",
                                "name": label,
                                "targets": [{"os": "default", "uri": url}],
                            }
                            for label, url in links
                        ]
                    }
                    if links
                    else {}
                ),
            }
        ).encode()
        return webhook_url, headers, body

    if provider == "telegram":
        token = (config.get("bot_token") or "").strip()
        chat_id = (config.get("chat_id") or "").strip()
        if not token or not chat_id:
            raise ValueError("Telegram requires bot_token and chat_id in config")
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        message: dict[str, Any] = {
            "chat_id": chat_id,
            "text": "\n".join(
                part for part in (summary, link_lines, detail[:3000]) if part
            ),
        }
        buttons = [
            {"text": label, "url": url}
            for label, url in links
            if is_approval and _is_public_url(url)
        ]
        if buttons:
            message["reply_markup"] = {"inline_keyboard": [buttons]}
        body = json.dumps(message).encode()
        return url, headers, body

    # Jira automation, Trello, ClickUp incoming webhooks — generic JSON card.
    body = json.dumps(
        {
            "source": "raicentral",
            "event_type": event_type,
            "summary": summary,
            "links": [{"label": label, "url": url} for label, url in links],
            "payload": payload,
        }
    ).encode()
    return webhook_url, headers, body
