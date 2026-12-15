"""Register a payments-demo system in a running RAICentral and write its connection.

Idempotent. It registers the MCP server and tools, the policy source and tool
rules, the agent with an approved version, a runtime identity and credential, an
``approval.*`` webhook endpoint, and optional chat alert channels. Then it writes
a connection manifest that ``core.RaiConnection.load`` reads, so an app only
needs the path to that file.

    set RAI_BASE_URL=http://localhost:8001
    set RAI_ADMIN_EMAIL=admin@raigateway.local
    set RAI_ADMIN_PASSWORD=ChangeMe123!
    set RAI_TOOL_URL=http://host.docker.internal:8765/invoke
    set RAI_WEBHOOK_URL=http://host.docker.internal:8766/webhooks/rai
    set RAI_ALERT_SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...   (optional)
    python examples/payments_demo/provision.py [system_key]

Secrets (the runtime credential, the webhook signing secret) are written only to
the gitignored manifest and are never printed. A credential is issued once; a
rerun keeps it. A webhook secret cannot be read back, so a rerun without the
manifest rotates it.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from payments_demo.catalog import (  # noqa: E402
    ALERT_CHANNELS,
    ALERT_EVENTS,
    DEFAULT_TOOL_URL,
    DEFAULT_WEBHOOK_URL,
    MCP_NAME,
    MCP_SERVER_KEY,
    SYSTEMS,
    WEBHOOK_EVENTS,
    system_by_key,
)
from payments_demo.core.admin_http import ApiError, items_of, request_json  # noqa: E402

HERE = Path(__file__).resolve().parent
Call = Callable[..., Any]

PROVIDER_LABELS = {
    "slack": "Slack",
    "telegram": "Telegram",
    "whatsapp": "WhatsApp",
    "microsoft_teams": "Teams",
    "discord": "Discord",
    "jira": "Jira",
}


class ProvisionError(Exception):
    pass


def manifest_path(system_key: str) -> Path:
    return HERE / f".rai-connection-{system_key}.json"


class Provisioner:
    """``call(method, path, payload=None)`` talks to the admin API."""

    def __init__(self, call: Call, *, log: Callable[[str], None] = print) -> None:
        self.call = call
        self.log = log

    # ------------------------------------------------------------------ main
    def provision(
        self,
        spec: Mapping[str, Any],
        *,
        base_url: str,
        tool_url: str,
        webhook_url: str,
        console_url: str,
        alert_env: Mapping[str, str],
        previous: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        previous = previous or {}
        mcp = self._mcp(tool_url)
        system = self._ai_system(spec)
        model = self._model(spec["model"])
        tools = {t["tool_key"]: self._tool(t, mcp["id"]) for t in spec["tools"]}
        source = self._policy_source(spec["policy"])
        self._tool_rules(spec, system["id"], tools, mcp["id"], source)
        agent = self._agent(system["id"], spec)
        deps = [
            ("model", model["id"]),
            ("mcp_server", mcp["id"]),
            *(("tool", t["id"]) for t in tools.values()),
        ]
        version = self._version(agent["id"], deps, spec["risk_tier"])
        self._dependencies(version["id"], deps)
        self._approve(system, agent, version)
        identity = self._identity(agent["id"], version["id"], spec["system_key"])
        agent_key = previous.get("agent_key")
        if not agent_key or previous.get("runtime_identity_id") != identity["id"]:
            issued = self.call(
                "POST", f"/v1/runtime-identities/{identity['id']}/credentials", {}
            )
            agent_key = issued["plaintext_secret"]
            self.log("  issued a new runtime credential")
        hook = self._webhook(spec["system_key"], webhook_url, previous)
        alerts = self._alerts(spec["system_key"], alert_env)
        return {
            "base_url": base_url.rstrip("/"),
            "console_url": console_url.rstrip("/"),
            "environment": "DEVELOPMENT",
            "integration_id": mcp["id"],
            "agent_key": agent_key,
            "tools": {key: tool["id"] for key, tool in tools.items()},
            "webhook_secret": hook["secret"],
            "webhook_endpoint_id": hook["id"],
            "tool_url": tool_url,
            "webhook_url": webhook_url,
            "alert_channels": alerts,
            "ai_system_id": system["id"],
            "agent_id": agent["id"],
            "agent_version_id": version["id"],
            "runtime_identity_id": identity["id"],
        }

    # -------------------------------------------------------------- registry
    def _list(self, path: str) -> list[dict[str, Any]]:
        return items_of(self.call("GET", path))

    def _mcp(self, tool_url: str) -> dict[str, Any]:
        existing = next(
            (
                r
                for r in self._list("/v1/registry/mcp-servers")
                if r.get("server_key") == MCP_SERVER_KEY
            ),
            None,
        )
        if existing:
            self.log("  MCP server exists; updating endpoint")
            return self.call(  # type: ignore[no-any-return]
                "PATCH",
                f"/v1/registry/mcp-servers/{existing['id']}",
                {
                    "endpoint_reference": tool_url,
                    "name": MCP_NAME,
                    "environment": "DEVELOPMENT",
                },
            )
        self.log("  registered MCP server")
        return self.call(  # type: ignore[no-any-return]
            "POST",
            "/v1/registry/mcp-servers",
            {
                "server_key": MCP_SERVER_KEY,
                "name": MCP_NAME,
                "description": "Tool endpoint for the payments demos (synthetic ledger).",
                "provider": "payments-demo",
                "environment": "DEVELOPMENT",
                "endpoint_reference": tool_url,
                "trust_classification": "INTERNAL",
            },
        )

    def _tool(self, tool: Mapping[str, Any], mcp_id: str) -> dict[str, Any]:
        for row in self._list("/v1/registry/tools"):
            if row.get("tool_key") == tool["tool_key"]:
                if row.get("consequential_action") != tool["consequential_action"]:
                    self.call(
                        "PATCH",
                        f"/v1/registry/tools/{row['id']}",
                        {"consequential_action": tool["consequential_action"]},
                    )
                    row["consequential_action"] = tool["consequential_action"]
                return row
        self.log(f"  registered tool {tool['tool_key']}")
        return self.call(  # type: ignore[no-any-return]
            "POST",
            "/v1/registry/tools",
            {
                "tool_key": tool["tool_key"],
                "name": tool["name"],
                "description": tool["description"],
                "category": tool["category"],
                "provider": "payments-demo",
                "mcp_server_id": mcp_id,
                "consequential_action": tool["consequential_action"],
            },
        )

    def _model(self, model: Mapping[str, Any]) -> dict[str, Any]:
        for row in self._list("/v1/registry/models"):
            if (
                row.get("provider") == model["provider"]
                and row.get("model_name") == model["model_name"]
                and row.get("model_version") == model.get("model_version")
            ):
                return row
        return self.call("POST", "/v1/registry/models", dict(model))  # type: ignore[no-any-return]

    def _ai_system(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        for row in self._list("/v1/ai-systems"):
            if row.get("system_key") == spec["system_key"]:
                if row.get("risk_tier") != spec["risk_tier"]:
                    self.log(f"  AI system risk tier -> {spec['risk_tier']}")
                    row = self.call(
                        "PATCH",
                        f"/v1/ai-systems/{row['id']}",
                        {"risk_tier": spec["risk_tier"]},
                    )
                return row
        self.log(f"  registered AI system {spec['system_key']}")
        return self.call(  # type: ignore[no-any-return]
            "POST",
            "/v1/ai-systems",
            {
                k: spec[k]
                for k in (
                    "system_key",
                    "name",
                    "description",
                    "business_purpose",
                    "risk_tier",
                    "data_classification",
                )
            },
        )

    def _policy_source(self, policy: Mapping[str, Any]) -> dict[str, Any]:
        found = self._list(
            f"/v1/policy-library?search={quote(policy['title'])}&limit=50"
        )
        for row in found:
            if row.get("title") == policy["title"]:
                return row
        return self.call(  # type: ignore[no-any-return]
            "POST",
            "/v1/policy-library",
            {
                "title": policy["title"],
                "source_type": "MANUAL_TEXT",
                "authority": policy["authority"],
                "jurisdiction": policy["jurisdiction"],
                "policy_type": policy["policy_type"],
                "version": policy["version"],
                "content_text": policy["content_text"],
            },
        )

    def _tool_rules(
        self,
        spec: Mapping[str, Any],
        system_id: str,
        tools: Mapping[str, Mapping[str, Any]],
        mcp_id: str,
        source: Mapping[str, Any],
    ) -> None:
        detail = self.call("GET", f"/v1/policy-library/{source['id']}") or {}
        obligations = detail.get("obligations") or []
        obligation_id = obligations[0]["id"] if obligations else None
        have = {
            r.get("title")
            for r in self._list(f"/v1/rai-rules?ai_system_id={system_id}&limit=200")
        }
        for rule in spec["tool_rules"]:
            if rule["title"] in have:
                continue
            self.call(
                "POST",
                f"/v1/ai-systems/{system_id}/policies/tool-rules",
                {
                    "title": rule["title"],
                    "description": rule.get("description"),
                    "mcp_server_id": mcp_id,
                    "tool_id": tools[rule["tool_key"]]["id"],
                    "effect": rule["effect"],
                    "required_approver_role": rule.get("required_approver_role"),
                    "severity": rule.get("severity"),
                    "category": rule.get("category"),
                    "conditions": rule.get("conditions") or [],
                    "source_policy_id": source["id"],
                    "source_obligation_id": obligation_id,
                },
            )
            self.log(f"  rule: {rule['title']}")

    # ----------------------------------------------------- agent and identity
    def _agent(self, system_id: str, spec: Mapping[str, Any]) -> dict[str, Any]:
        for row in self._list(f"/v1/ai-systems/{system_id}/agents"):
            if row.get("agent_key") == spec["agent_key"]:
                return row
        return self.call(  # type: ignore[no-any-return]
            "POST",
            f"/v1/ai-systems/{system_id}/agents",
            {
                "agent_key": spec["agent_key"],
                "name": spec["agent_name"],
                "description": spec["description"],
                "business_purpose": spec["business_purpose"],
            },
        )

    def _version(
        self, agent_id: str, deps: list[tuple[str, str]], risk_tier: str
    ) -> dict[str, Any]:
        # The runtime reads the tier from the approved version, and an approved
        # version cannot be edited. A version with another tier is never reused.
        rows = [
            r
            for r in self._list(f"/v1/agents/{agent_id}/versions")
            if r.get("risk_tier") == risk_tier
        ]
        if rows:
            version = rows[0]
            present = {
                (r.get("resource_type"), r.get("resource_id"))
                for r in self._list(f"/v1/agent-versions/{version['id']}/dependencies")
            }
            if (
                set(deps).issubset(present)
                or version.get("lifecycle_status") == "DRAFT"
            ):
                return version
        return self.call(  # type: ignore[no-any-return]
            "POST",
            f"/v1/agents/{agent_id}/versions",
            {
                "change_summary": "Payments demo version with registered dependencies.",
                "risk_tier": risk_tier,
                "configuration_snapshot": {
                    "source": "examples/payments_demo",
                    "execution": "rai_runtime_execute",
                    "dependencies": [
                        {"resource_type": k, "resource_id": v} for k, v in deps
                    ],
                },
            },
        )

    def _dependencies(self, version_id: str, deps: list[tuple[str, str]]) -> None:
        present = {
            (r.get("resource_type"), r.get("resource_id"))
            for r in self._list(f"/v1/agent-versions/{version_id}/dependencies")
        }
        for kind, resource_id in deps:
            if (kind, resource_id) in present:
                continue
            try:
                self.call(
                    "POST",
                    f"/v1/agent-versions/{version_id}/dependencies",
                    {
                        "resource_type": kind,
                        "resource_id": resource_id,
                        "usage_purpose": "payments-demo",
                        "required": True,
                    },
                )
            except ApiError as exc:
                if exc.status != 409:
                    raise

    def _approve(
        self,
        system: Mapping[str, Any],
        agent: Mapping[str, Any],
        version: Mapping[str, Any],
    ) -> None:
        """Runtime execution rechecks that system, agent and version are approved."""
        for path, current, field in (
            (
                f"/v1/ai-systems/{system['id']}/lifecycle",
                system.get("status"),
                "status",
            ),
            (f"/v1/agents/{agent['id']}/lifecycle", agent.get("status"), "status"),
            (
                f"/v1/agent-versions/{version['id']}/lifecycle",
                version.get("lifecycle_status"),
                "lifecycle_status",
            ),
        ):
            state = current or "DRAFT"
            for target in ("UNDER_REVIEW", "APPROVED"):
                if state == "APPROVED":
                    break
                if state == target:
                    continue
                body = self.call("POST", path, {"status": target})
                state = (body or {}).get(field) or target

    def _identity(
        self, agent_id: str, version_id: str, system_key: str
    ) -> dict[str, Any]:
        name = f"{system_key}-dev"
        for row in self._list(f"/v1/runtime-identities?agent_id={agent_id}"):
            if row.get("name") == name and row.get("agent_version_id") == version_id:
                return row
        return self.call(  # type: ignore[no-any-return]
            "POST",
            "/v1/runtime-identities",
            {
                "agent_id": agent_id,
                "agent_version_id": version_id,
                "name": name,
                "environment": "DEVELOPMENT",
            },
        )

    # ------------------------------------------------- webhook and alert chat
    def _webhook(
        self, system_key: str, url: str, previous: Mapping[str, Any]
    ) -> dict[str, str]:
        name = f"{system_key} approvals"
        existing = next(
            (
                r
                for r in self._list("/v1/productization/webhooks")
                if r.get("name") == name
            ),
            None,
        )
        try:
            if existing is None:
                created = self.call(
                    "POST",
                    "/v1/productization/webhooks",
                    {"name": name, "url": url, "event_types": WEBHOOK_EVENTS},
                )
                self.log("  registered approval webhook endpoint")
                return {
                    "id": created["endpoint"]["id"],
                    "secret": created["secret"],
                }
            self.call(
                "PATCH",
                f"/v1/productization/webhooks/{existing['id']}",
                {"url": url, "event_types": WEBHOOK_EVENTS, "enabled": True},
            )
            if (
                previous.get("webhook_secret")
                and previous.get("webhook_endpoint_id") == existing["id"]
            ):
                return {"id": existing["id"], "secret": previous["webhook_secret"]}
            # The signing secret is shown once at creation, so recover by rotating.
            rotated = self.call(
                "POST", f"/v1/productization/webhooks/{existing['id']}/rotate", {}
            )
            self.log("  rotated the webhook signing secret (no saved copy)")
            return {"id": existing["id"], "secret": rotated["secret"]}
        except ApiError as exc:
            if exc.status in (400, 422):
                raise ProvisionError(
                    f"RAICentral refused the webhook URL {url!r}: {exc.body}\n"
                    "For a local demo, start RAICentral with WEBHOOK_ALLOW_HTTP=true "
                    "and WEBHOOK_ALLOW_PRIVATE_HOSTS=true."
                ) from exc
            raise

    def _alerts(self, system_key: str, env: Mapping[str, str]) -> list[str]:
        """Chat channels that get a message, with a console link, per approval event."""
        existing = {
            r.get("name"): r
            for r in self._list("/v1/productization/alert-integrations")
        }
        created: list[str] = []
        for provider, fields in ALERT_CHANNELS.items():
            config = {key: env.get(var, "").strip() for key, var in fields.items()}
            if not all(config.values()):
                continue
            name = f"{system_key} approvals ({PROVIDER_LABELS[provider]})"
            row = existing.get(name)
            if row:
                self.call(
                    "PATCH",
                    f"/v1/productization/alert-integrations/{row['id']}",
                    {"event_types": ALERT_EVENTS, "config": config, "enabled": True},
                )
            else:
                self.call(
                    "POST",
                    "/v1/productization/alert-integrations",
                    {
                        "name": name,
                        "provider": provider,
                        "event_types": ALERT_EVENTS,
                        "config": config,
                    },
                )
            created.append(name)
            self.log(f"  alert channel: {name}")
        return created


def login(base: str, email: str, password: str) -> str:
    body = request_json(
        "POST", f"{base}/v1/auth/login", payload={"email": email, "password": password}
    )
    token = (body or {}).get("access_token")
    if not token:
        raise ProvisionError("Login did not return an access_token")
    return str(token)


def write_manifest(path: Path, manifest: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)  # holds credentials; best effort on Windows
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    keys = (argv if argv is not None else sys.argv[1:]) or [SYSTEMS[0]["system_key"]]
    env = os.environ
    base = env.get("RAI_BASE_URL", "http://localhost:8001").rstrip("/")
    token = login(
        base,
        env.get("RAI_ADMIN_EMAIL", "admin@raigateway.local"),
        env.get("RAI_ADMIN_PASSWORD", "ChangeMe123!"),
    )

    def call(method: str, path: str, payload: Any = None) -> Any:
        return request_json(method, f"{base}{path}", token=token, payload=payload)

    for key in keys:
        spec = system_by_key(key)
        path = manifest_path(key)
        previous = json.loads(path.read_text("utf-8")) if path.exists() else {}
        print(f"Provisioning {key}")
        manifest = Provisioner(call).provision(
            spec,
            base_url=base,
            tool_url=env.get("RAI_TOOL_URL", DEFAULT_TOOL_URL),
            webhook_url=env.get("RAI_WEBHOOK_URL", DEFAULT_WEBHOOK_URL),
            console_url=env.get("RAI_CONSOLE_URL", "http://localhost:3000"),
            alert_env=env,
            previous=previous,
        )
        write_manifest(path, manifest)
        print(f"Wrote {path.name} (contains credentials; gitignored)")
        if not manifest["alert_channels"]:
            print(
                "No chat alert channel configured. Set RAI_ALERT_SLACK_WEBHOOK_URL, "
                "RAI_ALERT_TELEGRAM_BOT_TOKEN + RAI_ALERT_TELEGRAM_CHAT_ID, or another "
                "RAI_ALERT_* group, then rerun."
            )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ProvisionError, ConnectionError) as exc:
        raise SystemExit(f"error: {exc}") from exc
    except ApiError as exc:
        raise SystemExit(f"error: {exc}") from exc
