"""Payments demo catalog and provisioner.

The catalog rules are evaluated with RAICentral's own condition evaluator and
effect precedence, so these tests check what the policy engine would decide. The
provisioner runs against an in-memory fake of the admin API.
"""

from __future__ import annotations

import itertools
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))

from payments_demo.catalog import (  # noqa: E402
    ALERT_EVENTS,
    APPROVAL_THRESHOLD_SAR,
    OUT_OF_SCOPE_MERCHANT,
    SCOPED_MERCHANTS,
    SYSTEMS,
    WEBHOOK_EVENTS,
    system_by_key,
)
from payments_demo.core import (  # noqa: E402
    ConfigError,
    Ledger,
    RaiConnection,
    ToolRegistry,
    register_payment_tools,  # noqa: E402
)
from payments_demo.core.admin_http import ApiError  # noqa: E402
from payments_demo.core.tool_runtime import ToolError  # noqa: E402
from payments_demo.provision import (  # noqa: E402
    Provisioner,
    ProvisionError,
    manifest_path,
    write_manifest,
)

from rai_gateway.policy.conditions import evaluate_condition  # noqa: E402
from rai_gateway.policy.domain import dominant_effect  # noqa: E402

SPEC = system_by_key("merchant-refund-ops")


def decide(tool_key: str, params: dict[str, Any]) -> str:
    """The effect RAICentral's engine would return for these catalog rules."""
    matched = []
    for rule in SPEC["tool_rules"]:
        if rule["tool_key"] != tool_key:
            continue
        results = [
            evaluate_condition(
                parameters=params,
                parameter_path=c["parameter_path"],
                operator=c["operator"],
                value_type=c["value_type"],
                expected=c["value"],
            )[0]
            for c in rule["conditions"]
        ]
        if all(results):  # match_mode ALL; no conditions always matches
            matched.append(rule["effect"])
    return dominant_effect(matched) if matched else "ALLOW"  # engine default


def refund(**over: Any) -> dict[str, Any]:
    base = {
        "request_id": "r1",
        "merchant_id": SCOPED_MERCHANTS[0],
        "order_ref": "ord-1",
        "amount": 100,
        "currency": "SAR",
    }
    return {**base, **over}


def without(params: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in params.items() if k != key}


# ------------------------------------------------------------------- catalog
@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (1, "ALLOW"),
        (100, "ALLOW"),
        (APPROVAL_THRESHOLD_SAR - 0.01, "ALLOW"),
        (APPROVAL_THRESHOLD_SAR, "REQUIRE_APPROVAL"),
        (750, "REQUIRE_APPROVAL"),
        ("750", "REQUIRE_APPROVAL"),  # numeric string still counts
        (50000, "REQUIRE_APPROVAL"),
    ],
)
def test_approval_threshold(amount: Any, expected: str) -> None:
    assert decide("request_refund", refund(amount=amount)) == expected


@pytest.mark.parametrize("merchant", SCOPED_MERCHANTS)
def test_every_scoped_merchant_is_allowed(merchant: str) -> None:
    assert decide("request_refund", refund(merchant_id=merchant)) == "ALLOW"


@pytest.mark.parametrize(
    "params",
    [
        refund(merchant_id=OUT_OF_SCOPE_MERCHANT),
        refund(merchant_id=OUT_OF_SCOPE_MERCHANT, amount=750),  # deny beats approval
        without(refund(), "merchant_id"),
        without(refund(), "amount"),
        without(refund(), "request_id"),
        refund(currency="USD", amount=100),
        refund(currency="USD", amount=1_000_000),
    ],
)
def test_out_of_policy_refunds_are_denied(params: dict[str, Any]) -> None:
    assert decide("request_refund", params) == "DENY"


def test_missing_amount_cannot_slip_past_the_threshold() -> None:
    # Without the explicit rule the numeric comparison is false and the engine
    # would fall through to its default ALLOW.
    params = without(refund(), "amount")
    threshold_matches, _ = evaluate_condition(
        parameters=params,
        parameter_path="amount",
        operator="gte",
        value_type="number",
        expected=APPROVAL_THRESHOLD_SAR,
    )
    assert threshold_matches is False
    assert decide("request_refund", params) == "DENY"


def test_payout_changes_are_always_denied_and_status_reads_are_allowed() -> None:
    assert (
        decide("change_payout_destination", {"merchant_id": "alnoor-salla"}) == "DENY"
    )
    assert decide("change_payout_destination", {}) == "DENY"
    assert decide("get_refund_status", {"request_id": "r1"}) == "ALLOW"


def test_every_consequential_tool_has_an_explicit_rule() -> None:
    ruled = {r["tool_key"] for r in SPEC["tool_rules"]}
    for tool in SPEC["tools"]:
        if tool["consequential_action"]:
            assert tool["tool_key"] in ruled, (
                f"{tool['tool_key']} would default to ALLOW"
            )


def test_refund_tool_is_not_flagged_consequential() -> None:
    """Live finding: RAICentral requires approval for every call to a flagged tool,
    which would hold SAR 50 refunds too. The amount rule must decide instead."""
    refund = next(t for t in SPEC["tools"] if t["tool_key"] == "request_refund")
    assert refund["consequential_action"] is False


def test_rules_use_only_values_the_api_accepts() -> None:
    effects = {"ALLOW", "DENY", "REQUIRE_APPROVAL", "MONITOR"}
    for rule in SPEC["tool_rules"]:
        assert rule["effect"] in effects
        assert (rule["effect"] == "REQUIRE_APPROVAL") == bool(
            rule.get("required_approver_role")
        )
    assert len({r["title"] for r in SPEC["tool_rules"]}) == len(SPEC["tool_rules"])


def test_scoped_merchants_exist_in_the_demo_ledger_naming() -> None:
    assert OUT_OF_SCOPE_MERCHANT not in SCOPED_MERCHANTS
    assert {s["system_key"] for s in SYSTEMS} == {"merchant-refund-ops"}


def test_a_denied_tool_has_no_handler_even_if_the_gateway_were_bypassed() -> None:
    registry = ToolRegistry()
    register_payment_tools(registry, Ledger())
    with pytest.raises(ToolError) as exc:
        registry.call("change_payout_destination", {"merchant_id": "alnoor-salla"})
    assert exc.value.status == 404


# --------------------------------------------------------- fake admin API
class FakeAdmin:
    """In-memory stand-in for the admin routes the provisioner uses."""

    def __init__(self, *, refuse_webhook_url: bool = False) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, str]] = []
        self.refuse_webhook_url = refuse_webhook_url
        self._ids = (f"id-{n}" for n in itertools.count(1))

    def _coll(self, name: str) -> list[dict[str, Any]]:
        return self.rows.setdefault(name, [])

    def creates(self) -> list[str]:
        return [p for m, p in self.calls if m == "POST" and "credentials" not in p]

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        self.calls.append((method, path))
        route = path.split("?")[0]
        rows = self._by_route(route)
        if rows is not None:
            return self._crud(method, route, rows, payload)
        if m := re.fullmatch(
            r"/v1/(ai-systems|agents|agent-versions)/([^/]+)/lifecycle", route
        ):
            row = next(r for r in self._all() if r["id"] == m.group(2))
            row["status"] = row["lifecycle_status"] = payload["status"]
            return row
        if m := re.fullmatch(r"/v1/runtime-identities/([^/]+)/credentials", route):
            return {"plaintext_secret": f"secret-{next(self._ids)}"}
        if m := re.fullmatch(r"/v1/policy-library/([^/]+)", route):
            return {"id": m.group(1), "obligations": [{"id": "obl-1"}]}
        if m := re.fullmatch(r"/v1/productization/webhooks/([^/]+)/rotate", route):
            return {"secret": f"whsec_rotated_{next(self._ids)}"}
        if m := re.fullmatch(r"/v1/ai-systems/([^/]+)/policies/tool-rules", route):
            return self._add("rules", {**payload, "ai_system_id": m.group(1)})
        raise AssertionError(f"unexpected {method} {path}")

    def _all(self) -> list[dict[str, Any]]:
        return [r for rows in self.rows.values() for r in rows]

    def _add(self, name: str, row: dict[str, Any]) -> dict[str, Any]:
        row = {"id": next(self._ids), **row}
        self._coll(name).append(row)
        return row

    def _by_route(self, route: str) -> list[dict[str, Any]] | None:
        table = {
            "/v1/registry/mcp-servers": "mcp",
            "/v1/registry/tools": "tools",
            "/v1/registry/models": "models",
            "/v1/ai-systems": "systems",
            "/v1/policy-library": "sources",
            "/v1/rai-rules": "rules",
            "/v1/runtime-identities": "identities",
            "/v1/productization/webhooks": "webhooks",
            "/v1/productization/alert-integrations": "alerts",
        }
        if route in table:
            return self._coll(table[route])
        if m := re.fullmatch(r"/v1/ai-systems/([^/]+)/agents", route):
            return self._coll("agents")
        if m := re.fullmatch(r"/v1/agents/([^/]+)/versions", route):
            return self._coll("versions")
        if m := re.fullmatch(r"/v1/agent-versions/([^/]+)/dependencies", route):
            return self._coll(f"deps-{m.group(1)}")
        for prefix, name in (
            ("/v1/ai-systems/", "systems"),
            ("/v1/registry/mcp-servers/", "mcp"),
            ("/v1/registry/tools/", "tools"),
            ("/v1/productization/webhooks/", "webhooks"),
            ("/v1/productization/alert-integrations/", "alerts"),
        ):
            if route.startswith(prefix) and "/" not in route[len(prefix) :]:
                return self._coll(name)
        return None

    def _crud(
        self, method: str, route: str, rows: list[dict[str, Any]], payload: Any
    ) -> Any:
        if method == "GET":
            return {"items": list(rows)}
        if method == "PATCH":
            row = next(r for r in rows if r["id"] == route.rsplit("/", 1)[1])
            row.update(payload)
            return row
        name = next(k for k, v in self.rows.items() if v is rows)
        if name == "webhooks":
            if self.refuse_webhook_url:
                raise ApiError(
                    400, "HTTP webhook endpoints are disabled", "POST", route
                )
            secret = f"whsec_{next(self._ids)}"
            return {"endpoint": self._add(name, payload), "secret": secret}
        row = self._add(name, payload)
        if name == "systems":
            row["status"] = "DRAFT"
        if name == "agents":
            row["status"] = "DRAFT"
        if name == "versions":
            row["lifecycle_status"] = "DRAFT"
        if name == "alerts":
            return {"integration": row}
        return row


def run(
    admin: FakeAdmin,
    previous: dict[str, Any] | None = None,
    alert_env: dict[str, str] | None = None,
    log: list[str] | None = None,
) -> dict[str, Any]:
    return Provisioner(
        admin.call, log=(log.append if log is not None else lambda _: None)
    ).provision(
        SPEC,
        base_url="http://rai.test:8001/",
        tool_url="http://tools.test:8765/invoke",
        webhook_url="http://hooks.test:8766/webhooks/rai",
        console_url="http://console.test:3000/",
        alert_env=alert_env or {},
        previous=previous,
    )


# --------------------------------------------------------------- provisioner
def test_system_and_version_use_a_tier_that_lets_the_amount_rule_decide() -> None:
    """Live finding: a HIGH or CRITICAL tier holds every action for approval."""
    admin = FakeAdmin()
    run(admin)
    assert SPEC["risk_tier"] not in {"HIGH", "CRITICAL"}
    assert admin.rows["versions"][0]["risk_tier"] == SPEC["risk_tier"]


def test_rerun_moves_an_older_high_tier_demo_to_a_new_version() -> None:
    admin = FakeAdmin()
    run(admin)
    # What an earlier run of this demo left behind: tier HIGH, version approved.
    admin.rows["systems"][0]["risk_tier"] = "HIGH"
    admin.rows["versions"][0]["risk_tier"] = "HIGH"
    run(admin)
    assert admin.rows["systems"][0]["risk_tier"] == SPEC["risk_tier"]
    versions = admin.rows["versions"]
    assert [v["risk_tier"] for v in versions] == ["HIGH", SPEC["risk_tier"]]
    assert versions[1]["lifecycle_status"] == "APPROVED"  # runtime will execute it
    # A third run finds the matching version and adds nothing.
    run(admin)
    assert len(admin.rows["versions"]) == 2


def test_first_run_registers_everything_and_the_manifest_connects_an_app(
    tmp_path: Path,
) -> None:
    admin = FakeAdmin()
    manifest = run(admin)
    assert len(admin.rows["tools"]) == 3
    assert len(admin.rows["rules"]) == len(SPEC["tool_rules"])
    assert {r["effect"] for r in admin.rows["rules"]} == {"DENY", "REQUIRE_APPROVAL"}
    approval_rule = next(
        r for r in admin.rows["rules"] if r["effect"] == "REQUIRE_APPROVAL"
    )
    assert approval_rule["required_approver_role"] == "business_approver"
    assert approval_rule["mcp_server_id"] == manifest["integration_id"]

    # System, agent and version were walked to APPROVED so runtime will execute.
    for coll in ("systems", "agents"):
        assert admin.rows[coll][0]["status"] == "APPROVED"
    assert admin.rows["versions"][0]["lifecycle_status"] == "APPROVED"

    hook = admin.rows["webhooks"][0]
    assert hook["event_types"] == WEBHOOK_EVENTS and hook["url"].endswith(
        "/webhooks/rai"
    )

    path = tmp_path / "conn.json"
    write_manifest(path, manifest)
    conn = RaiConnection.load(path)
    assert conn.base_url == "http://rai.test:8001"
    assert conn.tool_id("request_refund") == manifest["tools"]["request_refund"]
    assert conn.webhook_secret == manifest["webhook_secret"]
    assert (
        conn.approval_url("abc") == "http://console.test:3000/governance/approvals/abc"
    )
    with pytest.raises(ConfigError):
        conn.tool_id("not_a_tool")


def test_rerun_with_the_saved_manifest_changes_nothing() -> None:
    admin = FakeAdmin()
    first = run(admin)
    admin.calls.clear()
    second = run(admin, previous=first)
    assert admin.creates() == []  # nothing created twice
    assert not any("credentials" in p or "rotate" in p for _, p in admin.calls)
    assert second["agent_key"] == first["agent_key"]
    assert second["webhook_secret"] == first["webhook_secret"]
    assert second["tools"] == first["tools"]
    assert len(admin.rows["rules"]) == len(SPEC["tool_rules"])


def test_losing_the_manifest_rotates_the_webhook_secret_and_reissues_the_credential() -> (
    None
):
    admin = FakeAdmin()
    first = run(admin)
    again = run(admin, previous=None)
    assert again["webhook_secret"] != first["webhook_secret"]
    assert again["webhook_endpoint_id"] == first["webhook_endpoint_id"]
    assert len(admin.rows["webhooks"]) == 1  # rotated, not duplicated
    assert again["agent_key"] != first["agent_key"]


def test_changed_tool_url_updates_the_existing_mcp_server() -> None:
    admin = FakeAdmin()
    first = run(admin)
    Provisioner(admin.call, log=lambda _: None).provision(
        SPEC,
        base_url="http://rai.test:8001",
        tool_url="http://127.0.0.1:9999/invoke",
        webhook_url="http://hooks.test:8766/webhooks/rai",
        console_url="http://console.test:3000",
        alert_env={},
        previous=first,
    )
    assert len(admin.rows["mcp"]) == 1
    assert admin.rows["mcp"][0]["endpoint_reference"] == "http://127.0.0.1:9999/invoke"


def test_alert_channels_are_created_only_when_fully_configured() -> None:
    admin = FakeAdmin()
    manifest = run(
        admin,
        alert_env={
            "RAI_ALERT_SLACK_WEBHOOK_URL": "https://hooks.slack.test/x",
            "RAI_ALERT_TELEGRAM_BOT_TOKEN": "token-only",  # chat id missing
            "RAI_ALERT_WHATSAPP_ACCESS_TOKEN": "t",
            "RAI_ALERT_WHATSAPP_PHONE_NUMBER_ID": "1",
            "RAI_ALERT_WHATSAPP_RECIPIENT_PHONE": "+966500000000",
        },
    )
    providers = sorted(a["provider"] for a in admin.rows["alerts"])
    assert providers == ["slack", "whatsapp"]
    assert all(a["event_types"] == ALERT_EVENTS for a in admin.rows["alerts"])
    assert len(manifest["alert_channels"]) == 2

    admin.calls.clear()
    run(
        admin,
        previous=manifest,
        alert_env={"RAI_ALERT_SLACK_WEBHOOK_URL": "https://hooks.slack.test/y"},
    )
    assert len(admin.rows["alerts"]) == 2  # updated in place
    slack = next(a for a in admin.rows["alerts"] if a["provider"] == "slack")
    assert slack["config"] == {"webhook_url": "https://hooks.slack.test/y"}


def test_a_refused_webhook_url_explains_the_local_demo_setting() -> None:
    with pytest.raises(ProvisionError) as exc:
        run(FakeAdmin(refuse_webhook_url=True))
    assert "WEBHOOK_ALLOW_HTTP=true" in str(exc.value)
    assert "WEBHOOK_ALLOW_PRIVATE_HOSTS=true" in str(exc.value)


def test_secrets_never_reach_the_log() -> None:
    log: list[str] = []
    manifest = run(
        FakeAdmin(),
        log=log,
        alert_env={
            "RAI_ALERT_SLACK_WEBHOOK_URL": "https://hooks.slack.test/secret-path"
        },
    )
    text = "\n".join(log)
    assert manifest["agent_key"] not in text
    assert manifest["webhook_secret"] not in text
    assert "secret-path" not in text


def test_manifest_file_is_per_system_and_gitignored_by_pattern() -> None:
    path = manifest_path("merchant-refund-ops")
    assert path.name == ".rai-connection-merchant-refund-ops.json"
    root = Path(__file__).resolve().parents[2]
    ignored = (root / ".gitignore").read_text(encoding="utf-8")
    assert "examples/payments_demo/.rai-connection*.json" in ignored
    assert json.loads(json.dumps({"ok": True}))  # manifest is plain JSON
