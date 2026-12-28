# MCP gateway client example (RAI-WP24)

Minimal integration sketch for the governed MCP gateway. Replace IDs and the credential with values from your RaiCentral instance.

```python
import httpx

BASE = "http://127.0.0.1:8000"
MCP_SERVER_ID = "<mcp-server-uuid>"
RUNTIME_CREDENTIAL = "<runtime-credential-secret>"
OPERATOR_TOKEN = "<access token of a user with registry:write>"

with httpx.Client(base_url=BASE, timeout=30.0) as client:
    # 1) Governed discovery (operator) — never auto-activates tools
    discovered = client.post(
        f"/v1/mcp-gateway/servers/{MCP_SERVER_ID}/discover",
        headers={"Authorization": f"Bearer {OPERATOR_TOKEN}"},
    )
    discovered.raise_for_status()
    print("denied ads:", discovered.json().get("denied_advertisements"))

    # 2) Client-visible ACTIVE catalog
    catalog = client.get(
        f"/v1/mcp-gateway/servers/{MCP_SERVER_ID}/tools",
        headers={"X-Rai-Runtime-Credential": RUNTIME_CREDENTIAL},
    )
    catalog.raise_for_status()
    tools = catalog.json()["tools"]
    assert tools, "activate at least one trusted tool in the registry"
    tool = tools[0]

    # 3) Governed call with runtime identity → receipt
    call = client.post(
        f"/v1/mcp-gateway/servers/{MCP_SERVER_ID}/tools/call",
        headers={"X-Rai-Runtime-Credential": RUNTIME_CREDENTIAL},
        json={
            "tool_id": tool["tool_id"],
            "arguments": {"example": True},
            "execute": True,
        },
    )
    call.raise_for_status()
    body = call.json()
    assert body["allowed"] is True
    assert body["receipt_id"], "every allowed call must yield a receipt"
    assert body["execution_source"] == "MCP_PROXY"
    print("receipt:", body["receipt_id"])
```

Negative paths to verify in your environment:

- Omit `X-Rai-Runtime-Credential` → `401`
- Call a `DISCOVERED` (non-ACTIVE) tool → deny
- Pass arguments that violate the tool input schema → deny
