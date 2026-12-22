"""Per-agent connection/tool permission modes (governance_config).

`connection_permissions` maps tool name -> "allow" | "ask" | "deny":
- deny: tool removed from the agent's allowed set (fails closed per run).
- ask: tool always goes through the HITL approval queue.
- allow: no-op here (org guardrails in action_policy still win over it).

This is the per-connection gateway mode for agent tools; credential
scoping itself lives in aios/core/credential_scope.py.
"""

from __future__ import annotations


def connection_permission_sets(gov: dict | None) -> tuple[set[str], set[str]]:
    """Return (ask_tools, deny_tools) from governance_config."""
    perms = (gov or {}).get("connection_permissions")
    if not isinstance(perms, dict):
        return set(), set()
    ask: set[str] = set()
    deny: set[str] = set()
    for name, mode in perms.items():
        m = str(mode or "").strip().lower()
        if m == "ask":
            ask.add(str(name))
        elif m == "deny":
            deny.add(str(name))
    return ask, deny
