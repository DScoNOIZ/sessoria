# Quarantine note — sessoria (DRY-RUN)

New servers are auto-quarantined by the proxy; unquarantine is human-only
(never via LLM). Expected flow after the human applies `hub_add_server.json`:

1. Server appears quarantined; `retrieve_tools` excludes it until approved.
2. Human reviews the 14 tool definitions against the pin below, then approves.
3. Any later description/schema change re-blocks the tool until re-approved
   (rug-pull defense); `auto_approve_tool_changes` stays false.

Pin (tool-definition version + hash, human review baseline):

- TOOL_VERSION: 3.0.0
- tools.json sha256: 14ec17cedc3a878cad434f09b43d5fbd62794b372b11ad65ee2146a6066cc68e
- manifest source: `mcp/tools.json` (regenerate via
  `python3 mcp/__main__.py --dump-tools`; parity test `tests/test_stage3.py`
  fails the suite on drift)

Routing: 5 read-only tools -> call_tool_read, 4 ask-tier writes ->
call_tool_write, 5 deny-tier destructive -> call_tool_destructive.
Every modifying tool carries `intent_reason` (+ `intent_data_sensitivity`,
default `private`); execution without a reason is refused server-side.
