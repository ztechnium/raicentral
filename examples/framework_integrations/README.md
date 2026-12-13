# Framework integrations example (RAI-WP26)

Demonstrates ACS-backed authorize-before-execute for LangGraph-shaped tool events without importing LangGraph.

```bash
cd ../..  # repo root
uv run python examples/framework_integrations/demo_no_bypass.py
```

Expected: ALLOW path prints `executed`, DENY path prints `blocked` and refuses bypass.
